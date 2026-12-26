"""``--on-remote NAME``: the branch commands judge a second remote for one run (GitHub #955)."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest
from tests.support.git_fixtures import git_setup_timeout, run_git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_reject_remote import _worktree_problem
from claude_code_hooks_daemon.core.other_remotes import UnknownRemoteError, judge_on_remote
from claude_code_hooks_daemon.daemon.cli import _print_local_copy_first, build_parser

_REFUSED = 1
_USAGE = 2


def _bare(root: Path, name: str, default: str) -> Path:
    path = root / f"{name}.git"
    run_git(root, "init", "--bare", f"--initial-branch={default}", str(path))
    return path


def _branch(work: Path, name: str, base: str) -> None:
    run_git(work, "checkout", "-q", "-b", name, base)
    (work / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
    run_git(work, "add", f"{name}.txt")
    run_git(work, "commit", "-m", name)
    run_git(work, "checkout", "-q", "main")


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """``origin`` lands on ``main``; ``priv`` lands on ``line``, which holds ``done``."""
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    (work / ".claude" / "hooks-daemon").mkdir(parents=True)
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    run_git(work, "remote", "add", "origin", str(_bare(tmp_path, "origin", "main")))
    run_git(work, "remote", "add", "priv", str(_bare(tmp_path, "priv", "line")))
    run_git(work, "commit", "--allow-empty", "-m", "base")
    _branch(work, "done", "main")
    _branch(work, "open", "main")
    run_git(work, "checkout", "-q", "-b", "line", "main")
    run_git(work, "merge", "--no-ff", "-m", "land done", "done")
    run_git(work, "checkout", "-q", "main")
    run_git(work, "push", "origin", "main")
    run_git(work, "push", "priv", "line", "done", "open")
    for remote, default in (("origin", "main"), ("priv", "line")):
        run_git(work, "fetch", remote)
        run_git(work, "remote", "set-head", remote, default)
    return work


def _run(work: Path, *argv: str) -> int:
    args: argparse.Namespace = build_parser().parse_args(list(argv))
    args.project_root = work
    code: int = args.func(args)
    return code


def _output(work: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(work), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout


def _heads(work: Path, remote: str) -> str:
    return _output(work, "ls-remote", "--heads", remote)


class TestTheChosenRemote:
    def test_its_own_default_replaces_the_configured_one(self, work: Path) -> None:
        config = BranchesConfig(default="main")

        judged = judge_on_remote(work, config, "priv")

        assert (judged.remote, judged.default) == ("priv", "auto")
        assert judged.on_remote_args == ("--on-remote", "priv")
        assert (config.remote, config.on_remote_args) == ("origin", ())

    def test_the_projects_own_default_stays_protected(self, work: Path) -> None:
        judged = judge_on_remote(work, BranchesConfig(default="mine", protected_names=[]), "priv")

        assert judged.protected_names == ["mine"]

    def test_the_configured_remote_changes_nothing(self, work: Path) -> None:
        config = BranchesConfig()

        assert judge_on_remote(work, config, "origin") is config

    @pytest.mark.parametrize("name", ["nowhere", "--all", ""])
    def test_a_name_git_does_not_know_is_an_error(self, work: Path, name: str) -> None:
        with pytest.raises(UnknownRemoteError, match="origin, priv"):
            judge_on_remote(work, BranchesConfig(), name)


class TestDeleteBranch:
    def test_a_branch_merged_there_is_deleted_there(
        self, work: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _run(work, "delete-branch", "--remote-only", "--on-remote", "priv", "done") == 0

        assert "priv/done" in capsys.readouterr().out
        assert "refs/heads/done" not in _heads(work, "priv")
        assert "refs/heads/open" in _heads(work, "priv")

    @pytest.mark.parametrize("name", ["open", "line"])
    def test_unmerged_work_and_its_default_stay(
        self, work: Path, name: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = _run(work, "delete-branch", "--remote-only", "--on-remote", "priv", name)

        asked = "head a question `Delete priv/open at " in capsys.readouterr().err
        assert asked is (name == "open")

        assert code == _REFUSED
        assert f"refs/heads/{name}" in _heads(work, "priv")

    def test_a_refusal_names_the_vote_for_that_remote(
        self, work: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _run(work, "delete-branch", "--remote-only", "--on-remote", "priv", "open")

        advised = capsys.readouterr().err.split("branch-reject request <name> ")[1]
        assert advised.startswith("--remote-only --on-remote priv --reasons")

    def test_no_human_is_asked_about_a_branch_nothing_judged(
        self, work: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An unread remote proves neither merged nor unmerged: a command settles it, not a person."""
        run_git(work, "remote", "set-url", "priv", str(work / "gone.git"))

        assert _run(work, "delete-branch", "--remote-only", "--on-remote", "priv", "open") == 1
        assert "To ask a human" not in capsys.readouterr().err

    @pytest.mark.parametrize(
        "argv",
        [
            ("delete-branch", "--remote-only", "done"),
            ("delete-branch", "done"),
            ("branch-sweep", "--clean"),
            ("branch-sweep",),
        ],
    )
    def test_a_remote_whose_default_is_not_known_here_is_not_judged(
        self, work: Path, argv: tuple[str, ...], capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A remote added by hand has no recorded default: say how to record it, clean nothing."""
        run_git(work, "remote", "set-head", "priv", "--delete")

        with pytest.raises(SystemExit) as stopped:
            _run(work, *argv, "--on-remote", "priv")

        assert stopped.value.code == _USAGE
        said = capsys.readouterr().err
        assert "git remote set-head priv --auto" in said
        assert "branches.default" not in said

    def test_the_local_copy_is_judged_against_it(
        self, work: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _run(work, "delete-branch", "--dry-run", "done") == _REFUSED
        assert "--on-remote" in capsys.readouterr().out

        assert _run(work, "delete-branch", "--on-remote", "priv", "done") == 0
        assert "priv/line" in capsys.readouterr().out
        assert _output(work, "branch", "--list", "done") == ""

    def test_the_remote_copy_goes_alone(self, work: Path) -> None:
        assert _run(work, "delete-branch", "--remote-only", "--on-remote", "priv", "done") == 0

        assert "done" in _output(work, "branch", "--list", "done")

    def test_a_local_branch_whose_work_the_live_remote_lost_stays(
        self, work: Path, tmp_path: Path
    ) -> None:
        """The proof is the remote as it is now, never what was fetched before."""
        base = _output(work, "rev-parse", "main").strip()
        run_git(tmp_path / "priv.git", "update-ref", "refs/heads/line", base)
        run_git(tmp_path / "priv.git", "update-ref", "-d", "refs/heads/done")

        assert _run(work, "delete-branch", "--on-remote", "priv", "done") == _REFUSED
        assert "done" in _output(work, "branch", "--list", "done")

    def test_the_local_default_of_the_project_stays(self, work: Path) -> None:
        assert _run(work, "delete-branch", "--on-remote", "priv", "main") == _REFUSED
        assert "main" in _output(work, "branch", "--list", "main")

    @pytest.mark.parametrize(
        "argv",
        [
            ("delete-branch", "done"),
            ("branch-sweep",),
            ("branch-reject", "request", "open", "--reasons", "why"),
            ("branch-reject", "cite", "open", "--work", "#1"),
            ("branch-reject", "extend", "open", "--reason", "why"),
        ],
    )
    def test_an_unknown_remote_is_a_usage_error(
        self, work: Path, argv: tuple[str, ...], capsys: pytest.CaptureFixture[str]
    ) -> None:
        with pytest.raises(SystemExit) as stopped:
            _run(work, *argv, "--on-remote", "nowhere")
        assert stopped.value.code == _USAGE
        assert "nowhere" in capsys.readouterr().err


def _advised(said: str) -> list[str]:
    """Each delete or vote command the output tells the reader to run."""
    verbs = ("delete-branch ", "branch-reject request ")
    return [part for part in said.split("hooks-daemon ")[1:] if part.startswith(verbs)]


class TestTheAdvisedCommandsJudgeTheSameRemote:
    """A command printed without the option judges the project's remote, another question."""

    @pytest.fixture
    def landed_here(self, work: Path) -> Path:
        """``here`` is merged into origin's ``main`` only, so ``priv`` lacks it."""
        _branch(work, "here", "main")
        run_git(work, "merge", "--no-ff", "-m", "land here", "here")
        run_git(work, "push", "origin", "main")
        return work

    def test_a_refused_local_delete_names_the_vote_for_it(
        self, landed_here: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _run(landed_here, "delete-branch", "--on-remote", "priv", "here") == _REFUSED

        advised = _advised(capsys.readouterr().err)
        assert advised
        assert all("--on-remote priv" in command.split("`")[0] for command in advised)

    def test_the_projects_own_remote_needs_no_option(
        self, work: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _run(work, "delete-branch", "open") == _REFUSED

        assert "--on-remote " not in "".join(_advised(capsys.readouterr().err))

    def test_an_opened_vote_names_the_delete_for_it(
        self, landed_here: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        argv = ("branch-reject", "request", "here", "--reasons", "why", "--on-remote", "priv")
        assert _run(landed_here, *argv) == 0

        last = capsys.readouterr().out.rstrip().splitlines()[-1]
        assert last == "Then run: hooks-daemon delete-branch --on-remote priv here"

    def test_a_vote_that_is_not_needed_names_the_delete_for_it(
        self, work: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        argv = ("branch-reject", "request", "done", "--reasons", "why", "--on-remote", "priv")
        assert _run(work, *argv) == _REFUSED

        said = capsys.readouterr().err
        assert "Run: hooks-daemon delete-branch --on-remote priv done\n" in said
        assert len(_advised(said)) > 1
        assert all("--on-remote priv" in command for command in _advised(said))

    def test_a_branch_a_worktree_holds_names_the_delete_for_it(
        self, work: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        run_git(work, "worktree", "add", "-q", str(tmp_path / "linked"), "done")

        assert _run(work, "delete-branch", "--on-remote", "priv", "done") == _REFUSED

        assert "delete-branch --on-remote priv done`" in capsys.readouterr().out

    def test_a_remote_copy_a_worktree_holds_names_both_commands_for_it(self, work: Path) -> None:
        run_git(work, "checkout", "-q", "open")

        problem = _worktree_problem(work, "open", ("--on-remote", "priv"))

        assert problem is not None
        assert "branch-reject request --on-remote priv open --reasons" in problem
        assert "delete-branch --on-remote priv open`" in problem

    def test_the_local_copy_to_delete_first_is_judged_there(
        self, work: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Only ``priv`` holds ``open``, so only judged there is its local copy proven."""
        judged = judge_on_remote(work, BranchesConfig(), "priv")

        _print_local_copy_first(work, judged, "open", _output(work, "rev-parse", "open").strip())

        advised = _advised(capsys.readouterr().err)
        assert advised == ["delete-branch --on-remote priv open\n"]
        assert _run(work, *advised[0].split()) == 0


class TestBranchSweep:
    def test_the_report_lists_that_pool_with_commands_for_it(
        self, work: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _run(work, "branch-sweep", "--on-remote", "priv") == 0

        out = capsys.readouterr().out
        assert "done: merged into line (proven by priv/line)" in out
        assert "delete-branch --on-remote priv done" in out

    def test_the_plain_report_says_how_to_judge_the_other_remote(
        self, work: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _run(work, "branch-sweep") == 0

        assert "branch-sweep --on-remote <name>" in capsys.readouterr().out

    @pytest.mark.parametrize("flags", [(), ("--remote",)])
    def test_clean_deletes_only_there(self, work: Path, flags: tuple[str, ...]) -> None:
        """No local branch goes in bulk because another remote's line holds its work."""
        run_git(work, "push", "origin", "done")

        code = _run(work, "branch-sweep", "--clean", "--apply", "--on-remote", "priv", *flags)

        assert code == 0
        assert "done" in _output(work, "branch", "--list", "done")
        assert "refs/heads/done" not in _heads(work, "priv")
        assert "refs/heads/done" in _heads(work, "origin")
        assert "refs/heads/open" in _heads(work, "priv")
