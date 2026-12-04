"""Tests for the project-census core (Plan 00646 Task 4.2)."""

from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar

import pytest

from claude_code_hooks_daemon.core import worktree_side
from claude_code_hooks_daemon.core.project_census import (
    CensusFileError,
    CensusRoot,
    Project,
    RootProblem,
    ScopeKind,
    census_file_path,
    decide_scope,
    deepest_root,
    discover_projects,
    load_census_file,
    missing_file_text,
    read_project,
)
from claude_code_hooks_daemon.core.scratch_walk import WalkBudget
from claude_code_hooks_daemon.core.worktree_side import ClassifiedWorktree
from claude_code_hooks_daemon.utils.teamchat_seat import (
    CommandOutcome,
    CommandRunner,
    CommandStatus,
)
from tests.support import teamchat
from tests.support.census_fixtures import (
    FOREIGN_ROOT,
    add_worktree,
    foreignise,
    make_project,
    make_read_only,
    make_writable,
    snapshot,
)

_CLASSIFY_TARGET = "claude_code_hooks_daemon.core.project_census.classify_worktrees"

_RUNTIME_ENV = {"TEAMCHAT_RUNTIME": "/run/team/rt", "TEAMCHAT_KIT": "/opt/kit"}


def _runner(outcome: CommandOutcome) -> CommandRunner:
    def run(args: Sequence[str], env: Mapping[str, str], timeout: float) -> CommandOutcome:
        return outcome

    return run


def _ok(text: str) -> CommandRunner:
    return _runner(CommandOutcome(CommandStatus.OK, text, 0))


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class TestLocalFile:
    def test_path_is_in_the_untracked_dir_of_each_layout(self, tmp_path: Path) -> None:
        client = make_project(tmp_path, "c1", "client")
        own = make_project(tmp_path, "s1", "self")
        assert census_file_path(client) == (
            client / ".claude" / "hooks-daemon" / "untracked" / "project-census.yaml"
        )
        assert census_file_path(own) == own / "untracked" / "project-census.yaml"

    def test_absent_file_is_none(self, tmp_path: Path) -> None:
        assert load_census_file(tmp_path / "project-census.yaml") is None

    def test_missing_text_names_path_and_snippet(self, tmp_path: Path) -> None:
        text = missing_file_text(tmp_path / "project-census.yaml")
        assert "no census roots declared" in text
        assert str(tmp_path / "project-census.yaml") in text
        assert "version: 1" in text
        assert "roots:" in text

    def test_valid_file_loads(self, tmp_path: Path) -> None:
        path = tmp_path / "f.yaml"
        path.write_text(
            "version: 1\nroots:\n  - path: ~/work/one\n    team: alpha\n  - path: /srv/two\n",
            encoding="utf-8",
        )
        loaded = load_census_file(path)
        assert loaded is not None
        assert [(r.path, r.team) for r in loaded.roots] == [
            ("~/work/one", "alpha"),
            ("/srv/two", None),
        ]

    def test_empty_roots_is_valid(self, tmp_path: Path) -> None:
        path = tmp_path / "f.yaml"
        path.write_text("version: 1\nroots: []\n", encoding="utf-8")
        loaded = load_census_file(path)
        assert loaded is not None
        assert loaded.roots == []

    @pytest.mark.parametrize(
        "body",
        [
            "version: 1\nroots: [",  # not YAML
            "- just\n- a list\n",  # not a mapping
            "version: 2\nroots: []\n",  # wrong version
            "roots: []\n",  # no version
            "version: 1\nroots:\n  - path: relative/dir\n",
            "version: 1\nroots:\n  - path: /\n",
            "version: 1\nroots:\n  - path: /a\n  - path: /a\n",
            "version: 1\nroots:\n  - path: /a\n    colour: red\n",
            "version: 1\nroots: []\nextra: 1\n",
            "version: 1\nroots:\n  - path: /a\n    team: ''\n",
        ],
    )
    def test_malformed_file_raises_naming_the_path(self, tmp_path: Path, body: str) -> None:
        path = tmp_path / "f.yaml"
        path.write_text(body, encoding="utf-8")
        with pytest.raises(CensusFileError) as caught:
            load_census_file(path)
        assert str(path) in str(caught.value)

    def test_unreadable_file_raises(self, tmp_path: Path) -> None:
        path = tmp_path / "f.yaml"
        path.mkdir()  # a directory cannot be read as a file
        with pytest.raises(CensusFileError):
            load_census_file(path)


class TestScope:
    def test_human_terminal_sees_everything(self) -> None:
        scope = decide_scope({}, under_claude_code=False, detection_enabled=True)
        assert scope.kind is ScopeKind.ALL

    def test_agent_without_team_sees_own_project_only(self) -> None:
        scope = decide_scope({}, under_claude_code=True, detection_enabled=True)
        assert scope.kind is ScopeKind.OWN

    def test_resolved_seat_is_scoped_to_its_teams(self) -> None:
        scope = decide_scope(
            _RUNTIME_ENV,
            under_claude_code=True,
            detection_enabled=True,
            runner=_ok(teamchat.whoami(teamchat.seat("Alpha", "worker"))),
        )
        assert scope.kind is ScopeKind.SEAT
        assert scope.teams == ("alpha",)

    def test_runtime_set_even_in_a_terminal_is_never_the_full_census(self) -> None:
        scope = decide_scope(
            _RUNTIME_ENV,
            under_claude_code=False,
            detection_enabled=True,
            runner=_runner(CommandOutcome(CommandStatus.EXITED, "", teamchat.EXIT_NO_SESSION)),
        )
        assert scope.kind is ScopeKind.NONE

    def test_unresolved_probe_fails_closed(self) -> None:
        scope = decide_scope(
            _RUNTIME_ENV,
            under_claude_code=False,
            detection_enabled=True,
            runner=_ok("not json"),
        )
        assert scope.kind is ScopeKind.NONE

    def test_detection_off_with_runtime_fails_closed(self) -> None:
        scope = decide_scope(
            _RUNTIME_ENV,
            under_claude_code=False,
            detection_enabled=False,
            runner=_ok(teamchat.WORKER_ONLY),
        )
        assert scope.kind is ScopeKind.NONE


class TestDiscovery:
    def _discover(
        self, roots: list[CensusRoot], depth: int = 3
    ) -> tuple[list[Project], list[RootProblem]]:
        found = discover_projects(
            roots, max_depth=depth, budget=WalkBudget(seconds=30, max_inodes=10_000)
        )
        return found.projects, found.problems

    def test_finds_both_layouts_and_not_plain_repos(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        make_project(root, "client-one", "client")
        make_project(root / "nest", "self-one", "self")
        plain = root / "plain"
        plain.mkdir()
        (plain / ".git").mkdir()
        (root / "folder-without-git").mkdir()
        projects, problems = self._discover([CensusRoot(path=str(root), team="alpha")])
        assert problems == []
        assert sorted(p.path.name for p in projects) == ["client-one", "self-one"]
        assert {p.team for p in projects} == {"alpha"}

    def test_a_linked_worktree_is_not_a_project(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        repo = make_project(root, "main-one")
        wt = add_worktree(repo, "wt-a")
        (wt / ".claude" / "hooks-daemon").mkdir(parents=True)
        projects, _ = self._discover([CensusRoot(path=str(root))])
        assert [p.path.name for p in projects] == ["main-one"]

    def test_does_not_descend_into_a_project(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        outer = make_project(root, "outer")
        make_project(outer / "inner-dir", "inner")
        projects, _ = self._discover([CensusRoot(path=str(root))])
        assert [p.path.name for p in projects] == ["outer"]

    def test_max_depth_bounds_the_search(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        make_project(root / "a" / "b", "deep")
        assert self._discover([CensusRoot(path=str(root))], depth=1)[0] == []
        assert len(self._discover([CensusRoot(path=str(root))], depth=3)[0]) == 1

    def test_missing_root_is_a_problem_not_silence(self, tmp_path: Path) -> None:
        projects, problems = self._discover([CensusRoot(path=str(tmp_path / "absent"))])
        assert projects == []
        assert len(problems) == 1

    def test_spent_walk_budget_is_a_problem(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        make_project(root / "a", "p")
        found = discover_projects(
            [CensusRoot(path=str(root))],
            max_depth=3,
            budget=WalkBudget(seconds=30, max_inodes=1),
        )
        assert found.problems

    def test_symlinks_are_not_followed(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        root.mkdir()
        target = make_project(tmp_path / "elsewhere", "linked")
        (root / "link").symlink_to(target)
        assert self._discover([CensusRoot(path=str(root))])[0] == []


class TestReadProject:
    def test_counts_worktrees_and_branches(self, tmp_path: Path) -> None:
        repo = make_project(tmp_path, "p1")
        add_worktree(repo, "wt-a")
        report = read_project(Project(repo, None), budget_seconds=30.0)
        assert report.skipped == ""
        assert report.unreadable == ""
        assert report.worktree_counts == {"live": 1}
        assert report.branches is not None
        assert report.branches["open"] >= 1

    def test_foreign_side_project_is_not_misjudged(self, tmp_path: Path) -> None:
        repo = make_project(tmp_path, "p1")
        wt = add_worktree(repo, "wt-far")
        foreignise(repo, wt, "wt-far")
        report = read_project(Project(repo, None), budget_seconds=30.0)
        assert report.worktree_counts == {"foreign-side": 1}
        (line,) = report.worktree_lines
        assert line.side == "foreign-side"
        assert line.owner_root == FOREIGN_ROOT
        assert "truly-gone" not in report.worktree_counts

    def test_nothing_is_written_to_a_read_only_project(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        repo = make_project(tmp_path, "p1")
        add_worktree(repo, "wt-a")
        before = snapshot(repo)
        make_read_only(repo)
        try:
            with caplog.at_level(logging.WARNING):
                report = read_project(Project(repo, None), budget_seconds=30.0)
        finally:
            make_writable(repo)
        assert report.unreadable == ""
        assert snapshot(repo) == before
        assert not (repo / "untracked").exists()
        assert [r.message for r in caplog.records] == []

    def test_budget_spent_after_worktrees_skips_the_branches(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = make_project(tmp_path, "p1")
        clock = _Clock()
        real = worktree_side.classify_worktrees

        def slow(path: Path) -> tuple[ClassifiedWorktree, ...]:
            result = real(path)
            clock.now += 100.0
            return result

        monkeypatch.setattr(_CLASSIFY_TARGET, slow)
        report = read_project(Project(repo, None), budget_seconds=5.0, clock=clock)
        assert report.branches is None
        assert report.skipped == "budget spent after worktrees (branches not read)"
        assert report.worktree_counts == {}

    def test_not_a_repository_is_unreadable_not_empty(self, tmp_path: Path) -> None:
        folder = tmp_path / "nope"
        folder.mkdir()
        report = read_project(Project(folder, None), budget_seconds=30.0)
        assert report.unreadable


class TestInventoryNoWriteMode:
    def test_cache_path_none_leaves_no_cache_file(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.config.models import BranchesConfig
        from claude_code_hooks_daemon.core.branch_inventory import (
            CACHE_RELATIVE_PATH,
            build_inventory,
        )

        repo = make_project(tmp_path, "p1")
        build_inventory(repo, BranchesConfig(), cache_path=None)
        assert not (repo / CACHE_RELATIVE_PATH).exists()
        build_inventory(repo, BranchesConfig())
        assert (repo / CACHE_RELATIVE_PATH).exists()


def _budget() -> WalkBudget:
    return WalkBudget(seconds=30, max_inodes=10_000)


class TestNestedRoots:
    def _nested(self, tmp_path: Path) -> tuple[Path, Path]:
        outer = tmp_path / "outer-root"
        make_project(outer, "outer-proj")
        inner = outer / "nested"
        make_project(inner, "inner-proj")
        return outer, inner

    @pytest.mark.parametrize("reverse", [False, True])
    def test_deepest_declared_root_decides_the_team(self, tmp_path: Path, reverse: bool) -> None:
        outer, inner = self._nested(tmp_path)
        roots = [
            CensusRoot(path=str(outer), team="alpha"),
            CensusRoot(path=str(inner), team="beta"),
        ]
        if reverse:
            roots.reverse()
        found = discover_projects(roots, max_depth=3, budget=_budget())
        assert {p.path.name: p.team for p in found.projects} == {
            "outer-proj": "alpha",
            "inner-proj": "beta",
        }

    def test_a_teamless_nested_root_makes_the_team_unknown(self, tmp_path: Path) -> None:
        outer, inner = self._nested(tmp_path)
        roots = [CensusRoot(path=str(outer), team="alpha"), CensusRoot(path=str(inner))]
        found = discover_projects(roots, max_depth=3, budget=_budget())
        assert {p.path.name: p.team for p in found.projects} == {
            "outer-proj": "alpha",
            "inner-proj": None,
        }

    def test_a_project_under_two_roots_is_listed_once(self, tmp_path: Path) -> None:
        outer, inner = self._nested(tmp_path)
        roots = [
            CensusRoot(path=str(outer), team="alpha"),
            CensusRoot(path=str(inner), team="beta"),
        ]
        found = discover_projects(roots, max_depth=3, budget=_budget())
        assert len(found.projects) == 2


class _SpyPopen(subprocess.Popen[str]):
    """Records every ``git`` process started while installed (argv and environment)."""

    seen: ClassVar[list[tuple[list[str], dict[str, str]]]] = []
    on_git: ClassVar[Callable[[list[str]], None] | None] = None

    def __init__(self, args: Any, *rest: Any, **options: Any) -> None:
        argv = [str(part) for part in args] if isinstance(args, list) else [str(args)]
        if argv[0] == "git":
            type(self).seen.append((argv, dict(options.get("env") or {})))
            hook = type(self).on_git
            if hook is not None:
                hook(argv)
        super().__init__(args, *rest, **options)


@pytest.fixture
def git_spy(monkeypatch: pytest.MonkeyPatch) -> type[_SpyPopen]:
    _SpyPopen.seen = []
    _SpyPopen.on_git = None
    monkeypatch.setattr(subprocess, "Popen", _SpyPopen)
    return _SpyPopen


def _subcommand(argv: list[str]) -> str:
    rest = argv[1:]
    while rest and rest[0] in ("-C", "-c"):
        rest = rest[2:]
    return rest[0]


#: What the census may ask git: listings and reads that take no lock and write no file.
READ_ONLY_SUBCOMMANDS = frozenset(
    {
        "worktree",
        "rev-parse",
        "for-each-ref",
        "merge-base",
        "config",
        "symbolic-ref",
        "rev-list",
        "log",
        "show-ref",
        "cat-file",
        "diff",
        "diff-tree",
        "ls-tree",
        "show",
        "merge-tree",
        "var",
    }
)


class TestGitStaysReadOnly:
    def test_every_git_call_is_an_allowed_read_with_optional_locks_declined(
        self, tmp_path: Path, git_spy: type[_SpyPopen]
    ) -> None:
        repo = make_project(tmp_path, "p1")
        add_worktree(repo, "wt-a")
        git_spy.seen = []
        report = read_project(Project(repo, None), budget_seconds=30.0)
        assert report.unreadable == ""
        assert git_spy.seen, "the census ran no git at all"
        for argv, env in git_spy.seen:
            assert _subcommand(argv) in READ_ONLY_SUBCOMMANDS, argv
            if _subcommand(argv) == "worktree":
                assert argv[argv.index("worktree") + 1] == "list", argv
            assert env.get("GIT_OPTIONAL_LOCKS") == "0", argv

    def test_the_deadline_bounds_a_real_git_call(
        self, tmp_path: Path, git_spy: type[_SpyPopen]
    ) -> None:
        repo = make_project(tmp_path, "p1")
        clock = _Clock()
        git_spy.seen = []
        git_spy.on_git = lambda argv: setattr(clock, "now", clock.now + 100.0)
        report = read_project(Project(repo, None), budget_seconds=5.0, clock=clock)
        assert report.skipped == "budget spent before worktrees (nothing read)"
        assert report.unreadable == ""
        assert len(git_spy.seen) == 1, "git ran again after the deadline passed"


class TestOtherDaemonConfig:
    def test_a_block_this_version_cannot_validate_does_not_hide_the_branches(
        self, tmp_path: Path
    ) -> None:
        repo = make_project(tmp_path, "p1", "self")
        (repo / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\nfuture_block:\n  x: 1\nteam_seat:\n  detection: sometimes\n"
            "branches:\n  wip:\n    cap: 4\n",
            encoding="utf-8",
        )
        report = read_project(Project(repo, None), budget_seconds=30.0)
        assert report.unreadable == ""
        assert report.branches is not None


class TestTeamIsAFunctionOfThePathAndTheRoots:
    def _roots(self, tmp_path: Path) -> tuple[list[CensusRoot], Path]:
        outer = tmp_path / "outer-root"
        make_project(outer, "outer-proj")
        inner = outer / "nested"
        make_project(inner, "inner-proj")
        roots = [
            CensusRoot(path=str(outer), team="alpha"),
            CensusRoot(path=str(inner), team="beta"),
        ]
        return roots, inner

    @pytest.mark.parametrize("inodes", [1, 2, 3, 4, 5, 6])
    def test_a_spent_walk_budget_never_gives_a_nested_project_the_outer_team(
        self, tmp_path: Path, inodes: int
    ) -> None:
        roots, _ = self._roots(tmp_path)
        found = discover_projects(
            roots, max_depth=3, budget=WalkBudget(seconds=30, max_inodes=inodes)
        )
        teams = {p.path.name: p.team for p in found.projects}
        assert teams.get("inner-proj", "beta") == "beta"

    def test_deepest_root_is_one_shared_function(self, tmp_path: Path) -> None:
        roots, inner = self._roots(tmp_path)
        assert deepest_root(inner / "x" / "y", roots) == roots[1]
        assert deepest_root(Path(roots[0].path) / "other", roots) == roots[0]
        assert deepest_root(tmp_path / "elsewhere", roots) is None

    def test_an_unreadable_directory_is_attributed_to_the_deepest_root(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        roots, inner = self._roots(tmp_path)
        (inner / "locked").mkdir()
        real = os.scandir

        def scandir(path: Any) -> Any:
            if Path(path) == inner / "locked":
                raise PermissionError(13, "denied")
            return real(path)

        monkeypatch.setattr(os, "scandir", scandir)
        found = discover_projects(roots, max_depth=3, budget=_budget())
        unreadable = [p for p in found.problems if "cannot read" in p.text]
        assert unreadable
        assert {p.root.team for p in unreadable} == {"beta"}
