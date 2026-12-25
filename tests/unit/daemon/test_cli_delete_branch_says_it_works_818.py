"""``delete-branch`` says that it works before the first proof is done (GitHub #818)."""

from __future__ import annotations

import argparse

import pytest
from tests.unit.core.test_branch_delete_decision import World, git

from claude_code_hooks_daemon.daemon import branch_safety, cli
from claude_code_hooks_daemon.daemon.branch_safety import DeletionReport


@pytest.fixture
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    made = World(tmp_path_factory.mktemp("world"))
    (made.work / ".claude").mkdir()
    (made.work / ".claude" / "hooks-daemon.yaml").write_text(
        "version: '1.0'\nbranches:\n  default: main\n"
    )
    git(made.work, "branch", "done", "main")
    return made


@pytest.mark.parametrize("form", ["text", "json"])
def test_the_first_line_stands_before_the_first_proof(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], form: str
) -> None:
    said: list[str] = []

    def judged(*_args: object, **_kwargs: object) -> DeletionReport:
        said.append(capsys.readouterr().err)
        raise ValueError("far enough")

    monkeypatch.setattr(branch_safety, "delete_branches", judged)
    monkeypatch.setattr(cli, "get_project_path", lambda *_a, **_k: world.work)
    args = argparse.Namespace(
        project_root=world.work,
        branches=["done"],
        protected_ref=None,
        dry_run=True,
        format=form,
        remote_only=False,
        approval=None,
    )
    assert cli.cmd_delete_branch(args) == 2
    assert "judging 1 branch(es)" in said[0]
    assert "a re-run continues" in said[0]
