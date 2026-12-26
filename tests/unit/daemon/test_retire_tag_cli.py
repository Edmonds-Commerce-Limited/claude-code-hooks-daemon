"""The ``retire-tag`` command: what it prints, what it exits with, and that a dry run keeps all."""

import io
from pathlib import Path

import pytest
from tests.unit.core import test_tag_retire as fixtures

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.daemon.cli import apply_global_project_root, build_parser
from claude_code_hooks_daemon.daemon.retire_tag_cli import (
    MAX_LISTED_COMMITS,
    cmd_retire_tag,
    run_retire_tag,
)

repo = fixtures.repo
side = fixtures.side


def _run(repo: Path, *names: str, dry_run: bool = False) -> tuple[int, str]:
    out = io.StringIO()
    code = run_retire_tag(
        repo=repo, names=names, config=BranchesConfig(), dry_run=dry_run, stdout=out
    )
    return code, out.getvalue()


def test_a_proven_tag_goes_and_the_restore_line_brings_it_back(repo: Path) -> None:
    fixtures._git(repo, "tag", "-a", "hold/empty", "-m", "hold it")
    held = fixtures._git(repo, "rev-parse", "refs/tags/hold/empty")
    code, said = _run(repo, "hold/empty")
    assert code == 0
    assert "RETIRED hold/empty: its commit is on main" in said
    restore = f"git tag hold/empty {held}"
    assert restore in said
    assert fixtures._tags(repo) == []
    fixtures._git(repo, *restore.split()[1:])
    assert fixtures._git(repo, "rev-parse", "refs/tags/hold/empty") == held


def test_a_dry_run_keeps_the_tag(repo: Path) -> None:
    fixtures._git(repo, "tag", "hold/empty")
    code, said = _run(repo, "hold/empty", dry_run=True)
    assert code == 0
    assert "WOULD RETIRE hold/empty: its commit is on main" in said
    assert fixtures._tags(repo) == ["hold/empty"]


def test_a_refused_tag_names_its_commits_and_the_way_on(repo: Path, side: str) -> None:
    fixtures._git(repo, "tag", "hold/empty")
    code, said = _run(repo, "hold/x", "hold/empty")
    assert code == 1
    assert "REFUSED hold/x: it holds 1 commit main lacks" in said
    assert f"{side[:12]} write side.txt" in said
    assert "branch-reject request" in said
    assert "RETIRED hold/empty" in said
    assert fixtures._tags(repo) == ["hold/x"]


def test_a_long_list_of_commits_is_cut(repo: Path) -> None:
    fixtures._git(repo, "switch", "-q", "--detach")
    for number in range(MAX_LISTED_COMMITS + 2):
        fixtures._commit(repo, "side.txt", f"{number}\n")
    fixtures._git(repo, "tag", "hold/long")
    fixtures._git(repo, "switch", "-q", "main")
    code, said = _run(repo, "hold/long")
    assert code == 1
    assert said.count("write side.txt") == MAX_LISTED_COMMITS
    assert "and 2 more" in said


def test_a_name_that_is_no_tag_offers_no_vote(repo: Path) -> None:
    code, said = _run(repo, "absent")
    assert code == 1
    assert "REFUSED absent: there is no local tag" in said
    assert "branch-reject" not in said


def test_the_command_reads_the_project(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / ".claude" / "hooks-daemon").mkdir(parents=True)
    fixtures._git(repo, "tag", "hold/empty")
    args = build_parser().parse_args(
        ["--project-root", str(repo), "retire-tag", "--dry-run", "hold/empty"]
    )
    assert args.func is cmd_retire_tag
    assert args.func(apply_global_project_root(args)) == 0
    assert "WOULD RETIRE hold/empty" in capsys.readouterr().out
