"""The ``project-census`` core: a read-only look at the daemon installs on this machine.

Plan 00646 Task 4.2; the design is ``CLAUDE/Plan/00646-*/DESIGN-census.md``.

Three properties hold throughout:

* **Read-only.** All git goes through ``run_git`` (``GIT_OPTIONAL_LOCKS=0``).
  ``build_inventory`` runs in its no-write mode, ``classify_worktrees`` only
  lists and reads files, and ``fetch``, ``status``, ``prune`` and ``ls-remote``
  are never called.
* **Roots and team names live in a local, gitignored file**, never in tracked
  config. Some projects keep ``.claude/hooks-daemon.yaml`` in a public
  repository, so a root path would publish a home directory and a team map
  would map the estate. The file is ``<untracked dir>/project-census.yaml``.
* **Fail closed.** A session that holds a team seat sees only its own teams'
  projects; a seat that cannot be read sees none.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_inventory import (
    BranchInventoryError,
    Pool,
    build_inventory,
)
from claude_code_hooks_daemon.core.branch_sweep import pool_count
from claude_code_hooks_daemon.core.scratch_walk import WalkBudget
from claude_code_hooks_daemon.core.worktree_side import (
    ClassifiedWorktree,
    WorktreeSide,
    classify_worktrees,
)
from claude_code_hooks_daemon.daemon.install_layout import (
    get_untracked_dir,
    is_self_install_mode,
)
from claude_code_hooks_daemon.daemon.validation import load_config_safe
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import git_deadline, is_linked_worktree
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to
from claude_code_hooks_daemon.utils.teamchat_seat import (
    CommandRunner,
    SeatState,
    SessionSignals,
    default_command_runner,
    normalise_name,
    probe_seat_context,
)

logger = logging.getLogger(__name__)

_PRINTED_REASON: Final[str] = "the failure is printed on the project's census line and sets exit 3"

CENSUS_FILE_NAME: Final[str] = "project-census.yaml"
SCHEMA_VERSION: Final[int] = 1

#: Time and inode caps on the directory walk that finds the projects.
WALK_SECONDS: Final[float] = 30.0
WALK_MAX_INODES: Final[int] = 200_000

_GIT_ENTRY: Final[str] = ".git"
_HOME_PREFIX: Final[str] = "~/"


class CensusFileError(ValueError):
    """The local census file exists but cannot be used."""


class CensusRoot(BaseModel):
    """One directory searched for projects, with the team that owns it (if any)."""

    model_config = ConfigDict(extra="forbid")

    path: str
    team: str | None = None

    @field_validator("path")
    @classmethod
    def _path_is_a_machine_directory(cls, value: str) -> str:
        text = value.strip()
        if not (text.startswith("/") or text.startswith(_HOME_PREFIX)):
            raise ValueError(f"root path must be absolute or '~/'-prefixed, got {value!r}")
        if text.rstrip("/") == "":
            raise ValueError("root path must not be '/'")
        return text

    @field_validator("team")
    @classmethod
    def _team_is_a_name(cls, value: str | None) -> str | None:
        if value is not None and not normalise_name(value):
            raise ValueError(f"team is not a usable name: {value!r}")
        return value

    def resolved(self) -> Path:
        """The directory on this machine (``~/`` expanded)."""
        return Path(self.path).expanduser()


class CensusFile(BaseModel):
    """The local file's schema, version 1."""

    model_config = ConfigDict(extra="forbid")

    version: int
    roots: list[CensusRoot]

    @field_validator("version")
    @classmethod
    def _version_is_understood(cls, value: int) -> int:
        if value != SCHEMA_VERSION:
            raise ValueError(f"version {value} is not understood; only {SCHEMA_VERSION} is")
        return value

    @model_validator(mode="after")
    def _no_root_twice(self) -> CensusFile:
        paths = [root.path.rstrip("/") for root in self.roots]
        duplicates = sorted({path for path in paths if paths.count(path) > 1})
        if duplicates:
            raise ValueError(f"root listed more than once: {duplicates[0]}")
        return self


def census_file_path(project_root: Path) -> Path:
    """Where the local file lives: the daemon's untracked dir, for either install layout."""
    return get_untracked_dir(project_root) / CENSUS_FILE_NAME


def load_census_file(path: Path) -> CensusFile | None:
    """The parsed local file, or None when it does not exist.

    Raises:
        CensusFileError: The file exists but is unreadable, not YAML, or invalid.
            The message names the path and the reason, never the file's content.
    """
    if not path.exists():
        return None
    try:
        document: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
        raise CensusFileError(f"{path}: cannot be read as YAML ({type(exc).__name__})") from exc
    if not isinstance(document, dict):
        raise CensusFileError(f"{path}: expected a mapping with 'version' and 'roots'")
    try:
        return CensusFile.model_validate(document)
    except ValidationError as exc:
        reasons = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'file'}: {error['msg']}"
            for error in exc.errors()
        )
        raise CensusFileError(f"{path}: {reasons}") from exc


def missing_file_text(path: Path) -> str:
    """What to print when there is no local file: the path and the snippet to put in it."""
    return (
        "no census roots declared\n"
        f"Create {path} (it is gitignored; never put roots in tracked config):\n"
        f"version: {SCHEMA_VERSION}\n"
        "roots:\n"
        "  - path: ~/work/example   # absolute, or ~/-prefixed\n"
        "    team: example          # optional\n"
    )


# --- scope ------------------------------------------------------------------------


class ScopeKind(StrEnum):
    ALL = "all"
    SEAT = "seat"
    OWN = "own"
    NONE = "none"


@dataclass(frozen=True)
class CensusScope:
    """Which projects the session may see, decided once before any is read."""

    kind: ScopeKind
    teams: tuple[str, ...] = ()
    reason: str = ""


def decide_scope(
    environ: Mapping[str, str],
    *,
    under_claude_code: bool,
    detection_enabled: bool,
    runner: CommandRunner = default_command_runner,
) -> CensusScope:
    """The scope for the session whose environment is ``environ``.

    The probe runs once, uncached. A teamchat runtime that does not resolve a seat
    sees nothing: it must never open the human-terminal scope.
    """
    signals = SessionSignals.from_environ(environ)
    if signals.runtime:
        context = probe_seat_context(signals, detection_enabled=detection_enabled, runner=runner)
        if context.state is SeatState.RESOLVED:
            teams = tuple(sorted({normalise_name(team) for team in context.teams_held()} - {""}))
            return CensusScope(ScopeKind.SEAT, teams=teams)
        return CensusScope(ScopeKind.NONE, reason=f"seat not resolved ({context.reason.value})")
    if under_claude_code:
        return CensusScope(ScopeKind.OWN)
    return CensusScope(ScopeKind.ALL)


# --- discovery --------------------------------------------------------------------


@dataclass(frozen=True)
class Project:
    """A daemon install found under a root; ``team`` is its root's team."""

    path: Path
    team: str | None


@dataclass(frozen=True)
class RootProblem:
    """Something a walk could not do under one root; ``walk_stopped`` marks a spent budget."""

    root: CensusRoot
    text: str
    walk_stopped: bool = False
    path: Path | None = None


@dataclass
class Discovery:
    projects: list[Project] = field(default_factory=list)
    problems: list[RootProblem] = field(default_factory=list)


def is_census_project(path: Path) -> bool:
    """A main checkout (a ``.git`` directory) that is a client or a self-install."""
    if not (path / _GIT_ENTRY).is_dir() or is_linked_worktree(path):
        return False
    if (path / ".claude" / "hooks-daemon").is_dir():
        return True
    from claude_code_hooks_daemon.config.models import Config

    return is_self_install_mode(path) and Config.project_config_path(path).is_file()


def _children(directory: Path) -> tuple[list[Path], str]:
    """Subdirectories (symlinks not followed, dot-directories skipped) and an error text."""
    try:
        with os.scandir(directory) as entries:
            found = [
                Path(entry.path)
                for entry in entries
                if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False)
            ]
    except OSError as exc:
        return [], f"cannot read {directory}: {type(exc).__name__}"
    return sorted(found), ""


def deepest_root(path: Path, roots: list[CensusRoot]) -> CensusRoot | None:
    """The declared root with the longest path that contains ``path`` (None when none does).

    THE one rule that decides whose a project or a problem is. It is a pure function of
    the path and the declared roots, never of how far a walk got, so a spent walk budget
    cannot hand a nested root's project to the outer root's team.
    """
    target = path.resolve()
    best: CensusRoot | None = None
    best_depth = -1
    for root in roots:
        base = root.resolved().resolve()
        if path_is_relative_to(target, base) and len(base.parts) > best_depth:
            best, best_depth = root, len(base.parts)
    return best


def _walk_root(
    root: CensusRoot,
    max_depth: int,
    budget: WalkBudget,
    found: dict[Path, Path],
    problems: list[RootProblem],
) -> None:
    """Walk one root, recording the projects found and what could not be done."""
    top = root.resolved()
    if not top.is_dir():
        problems.append(RootProblem(root, f"root not found: {top}", path=top))
        return
    pending: list[tuple[Path, int]] = [(top, 0)]
    while pending:
        directory, depth = pending.pop()
        reason = budget.spend()
        if reason:
            problems.append(RootProblem(root, reason, True, directory))
            return
        children, error = _children(directory)
        if error:
            problems.append(RootProblem(root, error, path=directory))
        for child in children:
            if (child / _GIT_ENTRY).exists():
                if is_census_project(child):
                    found[child.resolve()] = child
            elif depth + 1 < max_depth:
                pending.append((child, depth + 1))


def discover_projects(roots: list[CensusRoot], *, max_depth: int, budget: WalkBudget) -> Discovery:
    """Every project under ``roots`` once, never descending into a git checkout.

    Each project and each problem belongs to the :func:`deepest_root` containing it,
    decided from the full declared list after the walk: a teamless deepest root makes the
    team unknown. Nothing is attributed by the walk that happened to reach it.
    """
    out = Discovery()
    found: dict[Path, Path] = {}
    raw: list[RootProblem] = []
    for root in roots:
        _walk_root(root, max_depth, budget, found, raw)
        if budget.spent_reason:
            break
    seen: set[tuple[Path | None, str]] = set()
    for problem in raw:
        owner = deepest_root(problem.path, roots) if problem.path is not None else None
        key = (problem.path, problem.text)
        if key not in seen:
            seen.add(key)
            named = owner or problem.root
            text = (
                f"walk stopped under {named.resolved()}: {problem.text}"
                if problem.walk_stopped
                else problem.text
            )
            out.problems.append(replace(problem, root=named, text=text))
    projects = [
        Project(path, owner.team if (owner := deepest_root(path, roots)) else None)
        for path in found.values()
    ]
    out.projects = sorted(projects, key=lambda p: str(p.path))
    return out


# --- reading one project ----------------------------------------------------------


@dataclass(frozen=True)
class WorktreeLine:
    """A linked worktree that is not plainly live."""

    path: str
    side: str
    owner_root: str | None


@dataclass
class ProjectReport:
    path: Path
    team: str | None
    worktree_counts: dict[str, int] = field(default_factory=dict)
    worktree_lines: tuple[WorktreeLine, ...] = ()
    branches: dict[str, int] | None = None
    skipped: str = ""
    unreadable: str = ""


def _worktree_lines(linked: list[ClassifiedWorktree]) -> tuple[WorktreeLine, ...]:
    return tuple(
        WorktreeLine(
            path=str(item.record.path),
            side=item.side.value,
            owner_root=str(item.foreign_root) if item.foreign_root is not None else None,
        )
        for item in linked
        if item.side is not WorktreeSide.LIVE
    )


def _read_branches(path: Path) -> dict[str, int]:
    block = (load_config_safe(path) or {}).get("branches")
    config = BranchesConfig() if block is None else BranchesConfig.model_validate(block)
    inventory = build_inventory(path, config, cache_path=None)
    return {
        pool.value: pool_count(inventory, pool) for pool in (Pool.OPEN, Pool.MERGED, Pool.PARKED)
    }


def read_project(
    project: Project,
    *,
    budget_seconds: float,
    clock: Callable[[], float] = time.monotonic,
) -> ProjectReport:
    """Read one project's worktree sides and branch pools within ``budget_seconds`` of git time.

    Never writes. A step the budget does not reach is reported in ``skipped``; one git or
    the project's own config could not answer is reported in ``unreadable``.
    """
    report = ProjectReport(project.path, project.team)
    deadline = clock() + budget_seconds
    after_worktrees = "budget spent after worktrees (branches not read)"

    def failed(step: str, spent: str, detail: str) -> None:
        if clock() >= deadline:
            report.skipped = spent
        else:
            report.unreadable = f"{step}: {detail}"

    with git_deadline(deadline, clock):
        try:
            classified = classify_worktrees(project.path)
        except RuntimeError as exc:
            log_and_continue(logger, exc, reason=_PRINTED_REASON, level=logging.INFO)
            failed("worktrees", "budget spent before worktrees (nothing read)", str(exc))
            return report
        linked = list(classified[1:])
        for item in linked:
            report.worktree_counts[item.side.value] = (
                report.worktree_counts.get(item.side.value, 0) + 1
            )
        report.worktree_lines = _worktree_lines(linked)
        if clock() >= deadline:
            report.skipped = after_worktrees
            return report
        try:
            report.branches = _read_branches(project.path)
        except (BranchInventoryError, ValueError, OSError, yaml.YAMLError) as exc:
            log_and_continue(logger, exc, reason=_PRINTED_REASON, level=logging.INFO)
            detail = str(exc) if isinstance(exc, BranchInventoryError) else type(exc).__name__
            failed("branches", after_worktrees, detail)
    return report
