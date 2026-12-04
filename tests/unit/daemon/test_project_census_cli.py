"""Tests for the ``project-census`` command (Plan 00646 Task 4.2)."""

from __future__ import annotations

import io
import json
import logging
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from tests.support import teamchat
from tests.support.census_fixtures import (
    add_worktree,
    foreignise,
    make_project,
    make_read_only,
    make_writable,
    snapshot,
)

from claude_code_hooks_daemon.config.models import Config, ProjectCensusConfig
from claude_code_hooks_daemon.core import project_census, worktree_side
from claude_code_hooks_daemon.core.worktree_side import ClassifiedWorktree
from claude_code_hooks_daemon.daemon.cli import build_parser
from claude_code_hooks_daemon.daemon.project_census_cli import (
    EXIT_BAD_OUTPUT,
    EXIT_INCOMPLETE,
    EXIT_OK,
    EXIT_USAGE,
    run_census,
)
from claude_code_hooks_daemon.utils.teamchat_seat import (
    CommandOutcome,
    CommandRunner,
    CommandStatus,
    default_command_runner,
)

_CLASSIFY_TARGET = "claude_code_hooks_daemon.core.project_census.classify_worktrees"

_SEAT_ENV = {"TEAMCHAT_RUNTIME": "/run/team/rt", "TEAMCHAT_KIT": "/opt/kit"}


def _whoami(text: str, code: int = 0) -> CommandRunner:
    def run(args: Sequence[str], env: Mapping[str, str], timeout: float) -> CommandOutcome:
        status = CommandStatus.OK if code == 0 else CommandStatus.EXITED
        return CommandOutcome(status, text, code)

    return run


def _write_file(home: Path, roots: list[tuple[Path, str | None]]) -> Path:
    lines = ["version: 1", "roots:" if roots else "roots: []"]
    for path, team in roots:
        lines.append(f"  - path: {path}")
        if team:
            lines.append(f"    team: {team}")
    target = project_census.census_file_path(home)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def _run(
    home: Path,
    *,
    environ: Mapping[str, str] | None = None,
    under_claude_code: bool = False,
    as_json: bool = False,
    output: Path | None = None,
    runner: CommandRunner = default_command_runner,
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = run_census(
        project_root=home,
        environ=environ or {},
        under_claude_code=under_claude_code,
        as_json=as_json,
        output=output,
        stdout=out,
        stderr=err,
        runner=runner,
    )
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """The project the command runs from: a self-install, so its untracked dir is ./untracked."""
    return make_project(tmp_path / "home-parent", "home", "self")


class TestConfigBlock:
    def test_defaults(self) -> None:
        block = Config().project_census
        assert block.enabled is True
        assert block.max_depth == 3
        assert block.per_project_budget_seconds == 10

    @pytest.mark.parametrize("key", ["roots", "teams"])
    def test_tracked_config_cannot_carry_roots_or_teams(self, key: str) -> None:
        with pytest.raises(ValueError):
            ProjectCensusConfig.model_validate({key: ["x"]})


class TestParser:
    def test_subcommand_is_registered(self) -> None:
        args = build_parser().parse_args(["project-census", "--json", "--output", "x.txt"])
        assert args.json is True
        assert args.output == Path("x.txt")
        assert callable(args.func)


class TestLocalFile:
    def test_absent_file_prints_path_and_snippet_and_exits_zero(self, home: Path) -> None:
        code, out, _ = _run(home)
        assert code == EXIT_OK
        assert "no census roots declared" in out
        assert str(project_census.census_file_path(home)) in out
        assert "version: 1" in out

    def test_empty_roots_prints_the_same_hint(self, home: Path) -> None:
        _write_file(home, [])
        code, out, _ = _run(home)
        assert code == EXIT_OK
        assert "no census roots declared" in out

    @pytest.mark.parametrize(
        "body",
        ["version: 1\nroots: [", "version: 9\nroots: []\n", "version: 1\nroots:\n  - path: rel\n"],
    )
    def test_malformed_file_exits_nonzero_naming_the_reason(self, home: Path, body: str) -> None:
        target = project_census.census_file_path(home)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        code, out, err = _run(home)
        assert code == EXIT_USAGE
        assert str(target) in err
        assert "no census roots declared" not in out
        assert out == ""


class TestHumanTerminal:
    def test_lists_every_project_with_counts(self, home: Path, tmp_path: Path) -> None:
        root = tmp_path / "root"
        one = make_project(root, "proj-one", "client")
        add_worktree(one, "wt-a")
        make_project(root, "proj-two", "self")
        _write_file(home, [(root, "alpha")])
        code, out, _ = _run(home)
        assert code == EXIT_OK
        assert "scope: all" in out
        assert "projects: 2" in out
        assert f"{one}  worktrees 1 (live 1)" in out
        assert "branches open" in out
        assert "proj-two" in out

    def test_json_document(self, home: Path, tmp_path: Path) -> None:
        root = tmp_path / "root"
        make_project(root, "proj-one")
        _write_file(home, [(root, None)])
        code, out, _ = _run(home, as_json=True)
        document = json.loads(out)
        assert code == EXIT_OK
        assert document["scope"] == "all"
        assert document["projects"][0]["path"].endswith("proj-one")
        assert set(document["projects"][0]["branches"]) == {"open", "merged", "parked"}

    def test_foreign_side_worktree_is_reported_with_its_owner_side(
        self, home: Path, tmp_path: Path
    ) -> None:
        root = tmp_path / "root"
        repo = make_project(root, "proj-one")
        wt = add_worktree(repo, "wt-far")
        recorded = foreignise(repo, wt, "wt-far")
        _write_file(home, [(root, None)])
        code, out, _ = _run(home)
        assert code == EXIT_OK
        assert "foreign-side 1" in out
        assert "owner side /nonexistent-foreign-root" in out
        assert "judge from that side" in out
        assert "truly-gone" not in out
        assert recorded in out

    def test_unreadable_root_is_reported_and_exits_incomplete(
        self, home: Path, tmp_path: Path
    ) -> None:
        _write_file(home, [(tmp_path / "absent", None)])
        code, out, _ = _run(home)
        assert code == EXIT_INCOMPLETE
        assert "root not found" in out


class TestReadOnly:
    def test_census_writes_nothing_to_read_only_projects(
        self, home: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        root = tmp_path / "root"
        client = make_project(root, "proj-client", "client")
        own = make_project(root, "proj-self", "self")
        add_worktree(client, "wt-a")
        add_worktree(own, "wt-b")
        _write_file(home, [(root, None)])
        before = snapshot(root)
        make_read_only(root)
        try:
            with caplog.at_level(logging.WARNING):
                code, out, _ = _run(home)
        finally:
            make_writable(root)
        assert code == EXIT_OK
        assert "projects: 2" in out
        assert snapshot(root) == before
        assert not (client / "untracked").exists()
        assert not (own / "untracked").exists()
        assert [r.message for r in caplog.records] == []


class TestSeatScoping:
    def _two_teams(self, home: Path, tmp_path: Path) -> tuple[Path, Path, Path]:
        a_root, b_root, free_root = tmp_path / "a", tmp_path / "b", tmp_path / "free"
        a = make_project(a_root, "alpha-proj")
        b = make_project(b_root, "beta-proj")
        c = make_project(free_root, "free-proj")
        _write_file(home, [(a_root, "alpha"), (b_root, "beta"), (free_root, None)])
        return a, b, c

    def test_seat_sees_only_its_team_and_a_withheld_count(self, home: Path, tmp_path: Path) -> None:
        a, b, c = self._two_teams(home, tmp_path)
        runner = _whoami(teamchat.whoami(teamchat.seat("alpha", "worker")))
        code, out, _ = _run(home, environ=_SEAT_ENV, under_claude_code=True, runner=runner)
        assert code == EXIT_OK
        assert str(a) in out
        assert "teams: alpha" in out
        assert "withheld: 2 projects" in out
        for hidden in (b, c):
            assert str(hidden) not in out
        assert "beta" not in out
        assert "free-proj" not in out

    def test_json_for_a_seat_also_omits_other_teams(self, home: Path, tmp_path: Path) -> None:
        self._two_teams(home, tmp_path)
        runner = _whoami(teamchat.whoami(teamchat.seat("alpha", "worker")))
        _, out, _ = _run(
            home, environ=_SEAT_ENV, under_claude_code=True, as_json=True, runner=runner
        )
        assert "beta" not in out
        assert json.loads(out)["withheld"] == 2

    def test_human_terminal_lists_the_unknown_team_project(
        self, home: Path, tmp_path: Path
    ) -> None:
        _, _, c = self._two_teams(home, tmp_path)
        _, out, _ = _run(home)
        assert str(c) in out
        assert "withheld" not in out

    @pytest.mark.parametrize(
        "runner",
        [_whoami("not json"), _whoami("", teamchat.EXIT_NO_SESSION)],
    )
    def test_unresolved_or_absent_seat_prints_no_project(
        self, home: Path, tmp_path: Path, runner: CommandRunner
    ) -> None:
        self._two_teams(home, tmp_path)
        code, out, _ = _run(home, environ=_SEAT_ENV, under_claude_code=True, runner=runner)
        assert code == EXIT_OK
        assert "scope: none" in out
        for name in ("alpha-proj", "beta-proj", "free-proj", str(tmp_path)):
            assert name not in out

    def test_agent_without_a_team_sees_only_its_own_project(
        self, home: Path, tmp_path: Path
    ) -> None:
        self._two_teams(home, tmp_path)
        code, out, _ = _run(home, under_claude_code=True)
        assert code == EXIT_OK
        assert "scope: own" in out
        assert str(home) in out
        assert "alpha-proj" not in out
        assert "withheld" not in out

    def test_seat_with_an_absent_file_still_prints_the_hint(self, home: Path) -> None:
        runner = _whoami(teamchat.whoami(teamchat.seat("alpha", "worker")))
        code, out, _ = _run(home, environ=_SEAT_ENV, under_claude_code=True, runner=runner)
        assert code == EXIT_OK
        assert "no census roots declared" in out


class TestBudget:
    def test_a_project_past_its_budget_prints_skipped_and_the_next_is_read(
        self, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "root"
        slow = make_project(root, "aaa-slow")
        make_project(root, "bbb-fast")
        _write_file(home, [(root, None)])
        now = [0.0]
        real = worktree_side.classify_worktrees

        def classify(path: Path) -> tuple[ClassifiedWorktree, ...]:
            result = real(path)
            if path == slow:
                now[0] += 1000.0
            return result

        monkeypatch.setattr(_CLASSIFY_TARGET, classify)
        out, err = io.StringIO(), io.StringIO()
        code = run_census(
            project_root=home,
            environ={},
            under_claude_code=False,
            as_json=False,
            output=None,
            stdout=out,
            stderr=err,
            clock=lambda: now[0],
        )
        text = out.getvalue()
        assert code == EXIT_INCOMPLETE
        assert f"{slow}  SKIPPED: budget spent after worktrees (branches not read)" in text
        fast_line = next(line for line in text.splitlines() if "bbb-fast" in line)
        assert "SKIPPED" not in fast_line
        assert "branches open" in text


class TestSwitchAndOutput:
    def test_disabled_prints_one_line(self, home: Path) -> None:
        (home / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\nproject_census:\n  enabled: false\n", encoding="utf-8"
        )
        code, out, _ = _run(home)
        assert code == EXIT_OK
        assert "disabled" in out
        assert len(out.strip().splitlines()) == 1

    def test_output_inside_untracked_dir_is_written(self, home: Path, tmp_path: Path) -> None:
        root = tmp_path / "root"
        make_project(root, "proj-one")
        _write_file(home, [(root, None)])
        target = home / "untracked" / "census-out.txt"
        code, out, _ = _run(home, output=target)
        assert code == EXIT_OK
        assert "proj-one" in target.read_text(encoding="utf-8")
        assert out == ""

    def test_output_outside_untracked_dir_is_refused(self, home: Path, tmp_path: Path) -> None:
        target = tmp_path / "elsewhere.txt"
        code, _, err = _run(home, output=target)
        assert code == EXIT_BAD_OUTPUT
        assert not target.exists()
        assert "untracked" in err


class TestNestedRootsDoNotLeak:
    def _alpha_runner(self) -> CommandRunner:
        return _whoami(teamchat.whoami(teamchat.seat("alpha", "worker")))

    def test_a_beta_root_nested_in_an_alpha_root_stays_hidden(
        self, home: Path, tmp_path: Path
    ) -> None:
        outer = tmp_path / "alpha-root"
        mine = make_project(outer, "alpha-proj")
        inner = outer / "deeper"
        theirs = make_project(inner, "beta-proj")
        _write_file(home, [(outer, "alpha"), (inner, "beta")])
        code, out, _ = _run(
            home, environ=_SEAT_ENV, under_claude_code=True, runner=self._alpha_runner()
        )
        assert code == EXIT_OK
        assert str(mine) in out
        assert str(theirs) not in out
        assert "beta-proj" not in out
        assert "withheld: 1 projects" in out

    def test_a_teamless_root_nested_in_an_alpha_root_stays_hidden(
        self, home: Path, tmp_path: Path
    ) -> None:
        outer = tmp_path / "alpha-root"
        make_project(outer, "alpha-proj")
        inner = outer / "deeper"
        theirs = make_project(inner, "loose-proj")
        _write_file(home, [(outer, "alpha"), (inner, None)])
        _, out, _ = _run(
            home, environ=_SEAT_ENV, under_claude_code=True, runner=self._alpha_runner()
        )
        assert str(theirs) not in out
        assert "withheld: 1 projects" in out

    def test_withheld_counts_each_hidden_project_once(self, home: Path, tmp_path: Path) -> None:
        outer = tmp_path / "alpha-root"
        make_project(outer, "alpha-proj")
        beta = outer / "b"
        make_project(beta, "beta-one")
        make_project(beta, "beta-two")
        loose = tmp_path / "loose"
        make_project(loose, "loose-one")
        _write_file(home, [(outer, "alpha"), (beta, "beta"), (loose, None)])
        _, out, _ = _run(
            home, environ=_SEAT_ENV, under_claude_code=True, runner=self._alpha_runner()
        )
        assert "withheld: 3 projects" in out
        assert "projects: 1" in out

    def test_a_spent_walk_budget_says_the_withheld_count_may_be_incomplete(
        self, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        alpha, beta = tmp_path / "a", tmp_path / "b"
        make_project(alpha / "x", "alpha-proj")
        make_project(beta / "y", "beta-proj")
        _write_file(home, [(alpha, "alpha"), (beta, "beta")])
        monkeypatch.setattr("claude_code_hooks_daemon.daemon.project_census_cli.WALK_MAX_INODES", 2)
        code, out, _ = _run(
            home, environ=_SEAT_ENV, under_claude_code=True, runner=self._alpha_runner()
        )
        assert code == EXIT_INCOMPLETE
        assert "may be incomplete" in out
        assert str(beta) not in out
        assert "beta" not in out

    def test_a_missing_root_of_another_team_is_not_named(self, home: Path, tmp_path: Path) -> None:
        mine = tmp_path / "a"
        make_project(mine, "alpha-proj")
        gone = tmp_path / "beta-root-missing"
        _write_file(home, [(mine, "alpha"), (gone, "beta")])
        code, out, _ = _run(
            home, environ=_SEAT_ENV, under_claude_code=True, runner=self._alpha_runner()
        )
        assert code == EXIT_OK
        assert "beta" not in out


class TestNestedRootBudgetAndProblems:
    def test_a_budget_spent_inside_the_nested_root_never_shows_its_project_to_alpha(
        self, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outer = tmp_path / "alpha-root"
        make_project(outer, "alpha-proj")
        inner = outer / "deeper"
        secret = make_project(inner, "beta-secret")
        _write_file(home, [(outer, "alpha"), (inner, "beta")])
        monkeypatch.setattr("claude_code_hooks_daemon.daemon.project_census_cli.WALK_MAX_INODES", 2)
        runner = _whoami(teamchat.whoami(teamchat.seat("alpha", "worker")))
        _, out, _ = _run(home, environ=_SEAT_ENV, under_claude_code=True, runner=runner)
        assert str(secret) not in out
        assert "beta-secret" not in out

    def test_an_unreadable_dir_in_a_nested_root_is_not_named_to_alpha(
        self, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outer = tmp_path / "alpha-root"
        make_project(outer, "alpha-proj")
        inner = outer / "deeper"
        make_project(inner, "beta-proj")
        locked = inner / "locked-dir"
        locked.mkdir()
        _write_file(home, [(outer, "alpha"), (inner, "beta")])
        real = os.scandir

        def scandir(path: Any) -> Any:
            if Path(path) == locked:
                raise PermissionError(13, "denied")
            return real(path)

        monkeypatch.setattr(os, "scandir", scandir)
        runner = _whoami(teamchat.whoami(teamchat.seat("alpha", "worker")))
        _, out, _ = _run(home, environ=_SEAT_ENV, under_claude_code=True, runner=runner)
        assert "locked-dir" not in out


class TestStopTextNamesTheOwner:
    def test_a_stop_inside_a_nested_root_does_not_name_the_outer_root_to_its_seat(
        self, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outer = tmp_path / "alpha-root"
        make_project(outer, "alpha-proj")
        inner = outer / "deeper"
        make_project(inner, "beta-proj")
        (inner / "sub").mkdir()
        _write_file(home, [(outer, "alpha"), (inner, "beta")])
        monkeypatch.setattr("claude_code_hooks_daemon.daemon.project_census_cli.WALK_MAX_INODES", 2)
        runner = _whoami(teamchat.whoami(teamchat.seat("beta", "worker")))
        _, out, _ = _run(home, environ=_SEAT_ENV, under_claude_code=True, runner=runner)
        assert f"under {outer}:" not in out
        assert f"walk stopped under {inner}" in out
