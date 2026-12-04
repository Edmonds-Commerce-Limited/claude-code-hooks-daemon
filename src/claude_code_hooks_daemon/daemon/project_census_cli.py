"""The ``project-census`` command: a read-only look at every daemon install under declared roots.

Plan 00646 Task 4.2. The roots and the team map are read from the census-only local
file (``core/project_census.py``), never from tracked config. Output goes to stdout, or
to a file inside this project's untracked directory; nothing is written into a scanned
project.

Exit codes::

    0  complete (also: no roots declared, disabled, scope sees nothing)
    2  ``--output`` names a path outside this project's untracked directory
    3  a project or root was skipped or unreadable
    4  usage or configuration error (an invalid config block or local file)
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final, TextIO

from claude_code_hooks_daemon.config.models import Config, ProjectCensusConfig
from claude_code_hooks_daemon.core.project_census import (
    WALK_MAX_INODES,
    WALK_SECONDS,
    CensusFileError,
    CensusScope,
    Discovery,
    Project,
    ProjectReport,
    ScopeKind,
    census_file_path,
    decide_scope,
    discover_projects,
    load_census_file,
    missing_file_text,
    read_project,
)
from claude_code_hooks_daemon.core.scratch_walk import WalkBudget
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.daemon.team_seat_cli import load_team_seat_config
from claude_code_hooks_daemon.utils.container_detection import running_under_claude_code
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to
from claude_code_hooks_daemon.utils.teamchat_seat import (
    CommandRunner,
    default_command_runner,
    normalise_name,
)

EXIT_OK: Final[int] = 0
EXIT_BAD_OUTPUT: Final[int] = 2
EXIT_INCOMPLETE: Final[int] = 3
EXIT_USAGE: Final[int] = 4


def _scope_text(scope: CensusScope) -> str:
    if scope.kind is ScopeKind.SEAT:
        return f"seat (teams: {', '.join(scope.teams)})"
    return scope.kind.value


def _project_document(report: ProjectReport, *, show_team: bool) -> dict[str, Any]:
    document: dict[str, Any] = {
        "path": str(report.path),
        "worktrees": dict(report.worktree_counts),
        "worktree_lines": [
            {"path": line.path, "side": line.side, "owner_root": line.owner_root}
            for line in report.worktree_lines
        ],
        "branches": report.branches,
        "skipped": report.skipped,
        "unreadable": report.unreadable,
    }
    if show_team:
        document["team"] = report.team
    return document


def _project_text(report: ProjectReport) -> list[str]:
    head = str(report.path)
    if report.unreadable and not report.worktree_counts and report.branches is None:
        return [f"{head}  UNREADABLE: {report.unreadable}"]
    if report.skipped and not report.worktree_counts and report.branches is None:
        return [f"{head}  SKIPPED: {report.skipped}"]
    total = sum(report.worktree_counts.values())
    detail = ", ".join(f"{side} {count}" for side, count in sorted(report.worktree_counts.items()))
    first = f"{head}  worktrees {total}" + (f" ({detail})" if detail else "")
    lines = [first]
    if report.branches is not None:
        b = report.branches
        lines.append(f"  branches open {b['open']}, merged {b['merged']}, parked {b['parked']}")
    for line in report.worktree_lines:
        owner = f"  owner side {line.owner_root}" if line.owner_root else ""
        advice = "  judge from that side" if line.side == "foreign-side" else ""
        lines.append(f"  {line.path}  {line.side}{owner}{advice}")
    if report.skipped:
        lines.append(f"  SKIPPED: {report.skipped}")
    if report.unreadable:
        lines.append(f"  UNREADABLE: {report.unreadable}")
    return lines


def _render_text(
    scope: CensusScope,
    reports: list[ProjectReport],
    problems: list[str],
    withheld: int | None,
    roots: int | None,
) -> str:
    header = [f"scope: {_scope_text(scope)}"]
    if roots is not None:
        header.append(f"roots: {roots}")
    header.append(f"projects: {len(reports)}")
    if withheld is not None:
        header.append(f"withheld: {withheld}")
    lines = ["  ".join(header)]
    for report in reports:
        lines.extend(_project_text(report))
    lines.extend(f"problem: {problem}" for problem in problems)
    if withheld is not None:
        lines.append(
            f"withheld: {withheld} projects outside this seat's teams or with no declared team"
        )
    return "\n".join(lines) + "\n"


def _render_json(
    scope: CensusScope,
    reports: list[ProjectReport],
    problems: list[str],
    withheld: int | None,
) -> str:
    document: dict[str, Any] = {
        "scope": scope.kind.value,
        "teams": list(scope.teams),
        "projects": [
            _project_document(report, show_team=scope.kind is ScopeKind.ALL) for report in reports
        ],
        "problems": problems,
        "withheld": withheld,
    }
    return json.dumps(document, indent=2) + "\n"


def _incomplete(reports: list[ProjectReport], problems: list[str]) -> bool:
    return bool(problems) or any(r.skipped or r.unreadable for r in reports)


_WITHHELD_INCOMPLETE: Final[str] = (
    "the walk budget ran out before every root was read: the withheld count may be incomplete"
)


def _team_in_scope(team: str | None, scope: CensusScope) -> bool:
    return scope.kind is ScopeKind.ALL or (team is not None and normalise_name(team) in scope.teams)


def _scoped(discovery: Discovery, scope: CensusScope) -> tuple[Discovery, int, list[str]]:
    """The part of one discovery the scope may show, how many projects it withholds, and problems.

    Every root is walked once; the team of a project is the deepest declared root's, so
    filtering AFTER the walk is what keeps a nested root's projects out of another team's
    census. A problem under a root outside the scope is never named: only a spent walk
    budget is reported, in words that carry no root.
    """
    shown = Discovery(
        projects=[p for p in discovery.projects if _team_in_scope(p.team, scope)],
    )
    withheld = len(discovery.projects) - len(shown.projects)
    texts: list[str] = []
    for problem in discovery.problems:
        if _team_in_scope(problem.root.team, scope):
            texts.append(problem.text)
        elif problem.walk_stopped and _WITHHELD_INCOMPLETE not in texts:
            texts.append(_WITHHELD_INCOMPLETE)
    return shown, withheld, texts


def run_census(
    *,
    project_root: Path,
    environ: Mapping[str, str],
    under_claude_code: bool,
    as_json: bool,
    output: Path | None,
    stdout: TextIO,
    stderr: TextIO,
    runner: CommandRunner = default_command_runner,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Run one census and print it; see the module docstring for the exit codes."""
    try:
        census_config: ProjectCensusConfig = Config.load_or_default(
            project_root / ".claude" / "hooks-daemon.yaml"
        ).project_census
        detection = load_team_seat_config(project_root).detection_enabled
    except ValueError as exc:
        stderr.write(f"error: invalid configuration: {exc}\n")
        return EXIT_USAGE
    if not census_config.enabled:
        stdout.write("project-census is disabled (project_census.enabled: false)\n")
        return EXIT_OK
    untracked = get_untracked_dir(project_root)
    if output is not None and not path_is_relative_to(output.resolve(), untracked.resolve()):
        stderr.write(f"error: --output must be inside this project's untracked dir {untracked}\n")
        return EXIT_BAD_OUTPUT

    scope = decide_scope(
        environ, under_claude_code=under_claude_code, detection_enabled=detection, runner=runner
    )
    discovery = Discovery()
    problems: list[str] = []
    withheld: int | None = None
    roots_declared: int | None = None
    if scope.kind is ScopeKind.OWN:
        discovery.projects.append(Project(project_root, None))
    elif scope.kind is ScopeKind.NONE:
        stdout.write(f"scope: none ({scope.reason}): no projects shown\n")
        return EXIT_OK
    else:
        local = census_file_path(project_root)
        try:
            census_file = load_census_file(local)
        except CensusFileError as exc:
            stderr.write(f"error: invalid census file: {exc}\n")
            return EXIT_USAGE
        if census_file is None or not census_file.roots:
            stdout.write(missing_file_text(local))
            return EXIT_OK
        budget = WalkBudget(seconds=WALK_SECONDS, max_inodes=WALK_MAX_INODES)
        everything = discover_projects(
            census_file.roots, max_depth=census_config.max_depth, budget=budget
        )
        discovery, hidden, problems = _scoped(everything, scope)
        roots_declared = len(census_file.roots) if scope.kind is ScopeKind.ALL else None
        if scope.kind is ScopeKind.SEAT:
            withheld = hidden

    reports = [
        read_project(project, budget_seconds=census_config.per_project_budget_seconds, clock=clock)
        for project in discovery.projects
    ]
    text = (
        _render_json(scope, reports, problems, withheld)
        if as_json
        else _render_text(scope, reports, problems, withheld, roots_declared)
    )
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    else:
        stdout.write(text)
    return EXIT_INCOMPLETE if _incomplete(reports, problems) else EXIT_OK


def main(
    *,
    project_root: Path,
    environ: Mapping[str, str],
    as_json: bool,
    output: Path | None,
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    """The command entry: reads whether this is an agent session from the real environment."""
    return run_census(
        project_root=project_root,
        environ=environ,
        under_claude_code=running_under_claude_code(),
        as_json=as_json,
        output=output,
        stdout=stdout,
        stderr=stderr,
    )
