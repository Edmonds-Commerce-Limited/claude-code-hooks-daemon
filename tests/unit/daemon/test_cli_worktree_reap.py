"""The command that lets a human act on the worktree report.

Plan 00349 Task 2.1 decided: report and offer, never reap automatically. This
is the "offer" — and the property that makes it safe to run without thinking is
that **doing nothing is the default**. Acting requires `--reap` on the command
line, so a curious `worktree-reap` shows you the situation and changes nothing.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.worktree_reaping import RunGit
from claude_code_hooks_daemon.daemon.cli import cmd_worktree_reap

pytestmark = pytest.mark.usefixtures(
    "default_branch_is_main", "listed_paths_exist", "worktree_record_holds_no_unique_commit"
)
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT

_LISTING = """worktree /repo
HEAD aaa
branch refs/heads/main

worktree /repo/.claude/worktrees/agent-clean-1
HEAD bbb
branch refs/heads/agent-clean-1

worktree /repo/.claude/worktrees/agent-dirty-2
HEAD ccc
branch refs/heads/agent-dirty-2
"""

#: The second sanctioned root (`core/worktree_paths.WORKTREE_DIR_PATTERNS`),
#: with a branch whose name does not match its directory.
_UNTRACKED_ROOT_LISTING = """worktree /repo
HEAD aaa
branch refs/heads/main

worktree /repo/untracked/worktrees/agent-clean-1
HEAD bbb
branch refs/heads/wip/renamed-branch
"""


class _FakeGit:
    """A repo with one reapable worktree and one the predicate refuses."""

    def __init__(self, listing: str = _LISTING) -> None:
        self.calls: list[tuple[str, ...]] = []
        self._listing = listing

    def __call__(self, cwd: Path, *args: str, **_: object) -> subprocess.CompletedProcess[str]:
        # An automatic removal leads with a `-c <setting>` pair; the fake reads the subcommand.
        args = args[2:] if args[:1] == ("-c",) else args
        self.calls.append(args)
        dirty = "agent-dirty-2" in str(cwd)
        if args[0] == "worktree" and args[1] == "list":
            return subprocess.CompletedProcess([], 0, self._listing, "")
        if args[0] == "worktree" and args[1] == "remove":
            self._forget(args)
            return subprocess.CompletedProcess([], 0, "", "")
        if args[0] == "rev-parse" and "--git-common-dir" in args:
            return subprocess.CompletedProcess([], 0, "/repo/.git\n", "")
        if args[0] == "status":
            return subprocess.CompletedProcess([], 0, "A  x.py\n" if dirty else "", "")
        if args[0] == "rev-list":
            return subprocess.CompletedProcess([], 0, "9\n" if dirty else "0\n", "")
        if args[0] == "cherry":
            return subprocess.CompletedProcess([], 0, "+ abc s\n" if dirty else "", "")
        if args[0] == "rev-parse":
            # The removal's proof reads the tip (Plan 00646 Task 2.2).
            return subprocess.CompletedProcess([], 0, "0123456789abcdef\n", "")
        # worktree remove / branch -d
        return subprocess.CompletedProcess([], 0, "", "")

    def _forget(self, args: tuple[str, ...]) -> None:
        """Drop the removed worktree's record, as git does: `worktree list` no longer shows it."""
        records = self._listing.strip().split("\n\n")
        kept = [r for r in records if not any(f"worktree {a}\n" in f"{r}\n" for a in args)]
        self._listing = "\n\n".join(kept) + "\n"

    @property
    def mutations(self) -> list[tuple[str, ...]]:
        """Only the git calls that CHANGE something.

        `branch` alone is too broad: the orphaned-branch report (Plan 00352)
        reads `branch --list` and `branch --merged`, which remove nothing. A
        predicate that counted those would fail on a command that had done
        exactly what it promised.
        """
        return [
            call
            for call in self.calls
            if (call[0] == "branch" and ("-d" in call or "-D" in call))
            or (call[0] == "worktree" and call[1] == "remove")
        ]


def _args(**overrides: object) -> argparse.Namespace:
    defaults: dict[str, object] = {
        "project_root": "/repo",
        "base_branch": "main",
        "reap": False,
        "only": None,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def _old_enough(_path: Path) -> float:
    return 999_999.0


def _nobody_home() -> dict[int, Path]:
    return {1: Path("/elsewhere")}


def _reap(args: argparse.Namespace, *, run_fn: RunGit) -> int:
    """`cmd_worktree_reap` with Plan 00372's age/process axis held old/empty.

    This file's subject is CLI wiring and report formatting, not that axis —
    held old/empty by default so it stays silent and every assertion here
    keeps isolating what it always meant to. The fake worktrees hold no ignored
    content either (the real-git cases are in
    ``test_cli_worktree_reap_ignored_content``).
    """
    return cmd_worktree_reap(
        args,
        run_fn=run_fn,
        age_fn=_old_enough,
        process_cwds_fn=_nobody_home,
        blockers_fn=lambda _path, _regenerable: (),
    )


@pytest.fixture
def git() -> _FakeGit:
    return _FakeGit()


@pytest.fixture
def branch_deletes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Branch deletes the reap asked for.

    A branch goes through the one delete decision and its conditional executor, which
    read the real repository; the fake git here has none, so the seam is recorded.
    """
    deleted: list[str] = []

    def _record(repo_root: Path, branch: str) -> str | None:
        deleted.append(branch)
        return None

    monkeypatch.setattr(
        "claude_code_hooks_daemon.core.worktree_reaping.decided_branch_delete", _record
    )
    return deleted


class TestTheDefaultChangesNothing:
    def test_no_worktree_or_branch_is_removed_without_the_flag(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(), run_fn=git)
        assert git.mutations == []

    def test_it_still_says_what_it_would_do(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(), run_fn=git)
        out = capsys.readouterr().out
        assert "agent-clean-1" in out
        assert "would remove" in out.lower()

    def test_it_explains_each_refusal_rather_than_just_omitting_it(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A worktree that silently vanishes from the report looks handled."""
        _reap(_args(), run_fn=git)
        out = capsys.readouterr().out
        assert "agent-dirty-2" in out
        assert "not safe to reap" in out


class TestActingRequiresTheFlag:
    def test_only_the_cleared_worktree_is_removed(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(reap=True), run_fn=git)
        removed = [call for call in git.mutations if call[0] == "worktree"]
        assert len(removed) == 1
        assert "agent-clean-1" in removed[0][2]

    def test_the_refused_worktree_gets_no_git_command(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(reap=True), run_fn=git)
        assert not any("agent-dirty-2" in " ".join(call) for call in git.mutations)

    def test_its_branch_goes_too(
        self, git: _FakeGit, branch_deletes: list[str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(reap=True), run_fn=git)
        assert "agent-clean-1" in branch_deletes

    def test_a_branch_another_worktree_still_holds_is_kept(
        self, branch_deletes: list[str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        shared = _LISTING + (
            "\nworktree /elsewhere/hidden\nHEAD ddd\nbranch refs/heads/agent-clean-1\n"
        )
        git = _FakeGit(shared)
        _reap(_args(reap=True), run_fn=git)
        assert "agent-clean-1" not in branch_deletes
        assert "kept the branch agent-clean-1" in capsys.readouterr().out

    def test_the_audit_line_names_the_proof_the_removal_rested_on(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(reap=True), run_fn=git)
        out = capsys.readouterr().out
        assert "REAPED" in out
        assert "(proof: tip 0123456789ab, 0 changed, 0 untracked)" in out


class _CommitLandsAfterTheRead(_FakeGit):
    """A worktree whose tip moves after its state was read, before its proof is."""

    def __init__(self) -> None:
        super().__init__()
        self.tip = "a" * 40

    def commit_lands(self, _path: Path) -> float:
        """The age read is the last of a worktree's state reads: the commit lands after it."""
        self.tip = "b" * 40
        return _old_enough(_path)

    def __call__(self, cwd: Path, *args: str, **kw: object) -> subprocess.CompletedProcess[str]:
        if args[0] == "rev-parse" and "agent-clean-1" in str(cwd):
            self.calls.append(args)
            return subprocess.CompletedProcess([], 0, self.tip + "\n", "")
        return super().__call__(cwd, *args, **kw)


class TestACommitBetweenTheReadAndTheProof:
    def test_a_commit_landing_after_the_state_was_read_keeps_the_worktree(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git = _CommitLandsAfterTheRead()
        cmd_worktree_reap(
            _args(reap=True),
            run_fn=git,
            age_fn=git.commit_lands,
            process_cwds_fn=_nobody_home,
            blockers_fn=lambda _path, _regenerable: (),
        )
        out = capsys.readouterr().out
        assert not any(call[0] == "worktree" for call in git.mutations)
        assert "KEEP" in out
        assert "agent-clean-1" in out
        assert "tip" in out

    def test_a_tip_that_did_not_move_is_still_removed(self, git: _FakeGit) -> None:
        _reap(_args(reap=True), run_fn=git)
        assert any(call[0] == "worktree" for call in git.mutations)


class _RefusingGit(_FakeGit):
    """A repo whose `worktree remove` always fails with the given result."""

    def __init__(self, returncode: int, stderr: str) -> None:
        super().__init__()
        self._failure = subprocess.CompletedProcess([], returncode, "", stderr)

    def __call__(self, cwd: Path, *args: str, **_: object) -> subprocess.CompletedProcess[str]:
        args = args[2:] if args[:1] == ("-c",) else args
        if args[0] == "worktree" and args[1] == "remove":
            self.calls.append(args)
            return self._failure
        return super().__call__(cwd, *args)


class TestAFailedRemovalIsNotLabelledADryRun:
    """N464: `--reap` ran, git failed, and the line still read DRY-RUN."""

    def test_a_git_refusal_under_reap_is_not_a_dry_run(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(reap=True), run_fn=_RefusingGit(1, "contains modified files"))
        out = capsys.readouterr().out
        assert "contains modified files" in out
        assert "DRY-RUN" not in out
        assert "FAILED" in out

    def test_a_timed_out_removal_under_reap_is_not_a_dry_run(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(reap=True), run_fn=_RefusingGit(GIT_TIMED_OUT, "timed out after 300 seconds"))
        out = capsys.readouterr().out
        assert "DRY-RUN" not in out
        assert "interrupted" in out

    def test_a_real_dry_run_is_still_labelled_as_one(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(), run_fn=git)
        assert "DRY-RUN" in capsys.readouterr().out


class TestTheWorktreeIsAddressedWhereGitSaidItIs:
    """`untracked/worktrees/` is sanctioned too, so the root cannot be assumed."""

    def test_a_worktree_under_the_untracked_root_is_removed_by_its_real_path(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git = _FakeGit(listing=_UNTRACKED_ROOT_LISTING)
        _reap(_args(reap=True), run_fn=git)
        removed = [call for call in git.mutations if call[0] == "worktree"]
        assert [call[2] for call in removed] == ["/repo/untracked/worktrees/agent-clean-1"]

    def test_the_dry_run_report_names_the_path_that_exists(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A report naming a path that is not there reads as a failed reap."""
        _reap(_args(), run_fn=_FakeGit(listing=_UNTRACKED_ROOT_LISTING))
        out = capsys.readouterr().out
        assert "/repo/untracked/worktrees/agent-clean-1" in out
        assert "/repo/.claude/worktrees/agent-clean-1" not in out

    def test_the_branch_deleted_is_the_one_the_worktree_had_checked_out(
        self, branch_deletes: list[str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        git = _FakeGit(listing=_UNTRACKED_ROOT_LISTING)
        _reap(_args(reap=True), run_fn=git)
        assert branch_deletes == ["wip/renamed-branch"]


class TestARepositoryWithNoAgentWorktrees:
    """The ordinary case for anyone who has never dispatched one."""

    @staticmethod
    def _no_worktrees(cwd: Path, *args: str, **_: object) -> subprocess.CompletedProcess[str]:
        if args[0] == "worktree":
            return subprocess.CompletedProcess([], 0, "worktree /repo\nHEAD aaa\n", "")
        if args[0] == "rev-parse":
            return subprocess.CompletedProcess([], 0, "/repo/.git\n", "")
        # The orphaned-branch listing (Plan 00352) is asked for even here,
        # because a repository can hold branches after its worktrees are gone —
        # that IS the case that plan exists for. Empty means none.
        if args[0] == "branch" and "-d" not in args and "-D" not in args:
            return subprocess.CompletedProcess([], 0, "", "")
        raise AssertionError(f"nothing that changes state should be asked: {args}")

    def test_it_says_so_and_succeeds(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = _reap(_args(), run_fn=self._no_worktrees)
        assert exit_code == 0
        assert "No agent worktrees found" in capsys.readouterr().out


class TestActingOnOneWorktree:
    """Without this, a human wanting rid of ONE must take all fifteen."""

    def test_only_the_named_worktree_is_removed(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(reap=True, only=["agent-clean-1"]), run_fn=git)
        removed = [call for call in git.mutations if call[0] == "worktree"]
        assert len(removed) == 1
        assert "agent-clean-1" in removed[0][2]

    def test_naming_a_worktree_the_predicate_refuses_removes_nothing(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Naming one is a choice of TARGET, never an override of the check."""
        _reap(_args(reap=True, only=["agent-dirty-2"]), run_fn=git)
        assert git.mutations == []

    def test_an_unknown_name_is_an_error_not_a_silent_no_op(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A typo that quietly does nothing reads exactly like success."""
        exit_code = _reap(_args(reap=True, only=["agent-typo-9"]), run_fn=git)
        assert exit_code != 0
        assert git.mutations == []
        assert "agent-typo-9" in capsys.readouterr().out

    def test_the_report_narrows_too(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _reap(_args(only=["agent-clean-1"]), run_fn=git)
        out = capsys.readouterr().out
        assert "agent-clean-1" in out
        assert "agent-dirty-2" not in out


_TWO_CLEAN_LISTING = """worktree /repo
HEAD aaa
branch refs/heads/main

worktree /repo/.claude/worktrees/agent-clean-1
HEAD bbb
branch refs/heads/agent-clean-1

worktree /repo/.claude/worktrees/agent-clean-2
HEAD ccc
branch refs/heads/agent-clean-2
"""


class TestRepeatedOnly:
    """GitHub #494: a repeated `--only` once kept the last name and dropped the rest."""

    def test_the_flag_is_repeatable_on_the_command_line(self) -> None:
        from claude_code_hooks_daemon.daemon.cli import build_parser

        parsed = build_parser().parse_args(["worktree-reap", "--only", "a", "--only", "b"])
        assert parsed.only == ["a", "b"]

    def test_the_help_says_the_flag_may_repeat(self) -> None:
        from claude_code_hooks_daemon.daemon.cli import build_parser

        parser = build_parser()
        subparsers = next(
            action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
        )
        help_text = subparsers.choices["worktree-reap"].format_help()
        assert "more than once" in " ".join(help_text.split())

    def test_two_named_worktrees_are_both_reaped(self, capsys: pytest.CaptureFixture[str]) -> None:
        fake = _FakeGit(_TWO_CLEAN_LISTING)
        exit_code = _reap(_args(reap=True, only=["agent-clean-1", "agent-clean-2"]), run_fn=fake)
        removed = [call for call in fake.mutations if call[0] == "worktree"]
        assert len(removed) == 2
        out = capsys.readouterr().out
        assert out.count("REAPED") == 2
        assert exit_code == 0

    def test_a_valid_and_an_unknown_name_reap_the_valid_and_fail(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = _reap(_args(reap=True, only=["agent-typo-9", "agent-clean-1"]), run_fn=git)
        removed = [call for call in git.mutations if call[0] == "worktree"]
        assert len(removed) == 1
        assert "agent-clean-1" in removed[0][2]
        out = capsys.readouterr().out
        assert "agent-typo-9" in out
        assert "REAPED" in out
        assert exit_code != 0

    def test_a_refused_name_among_reapable_ones_still_fails_the_run(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = _reap(_args(reap=True, only=["agent-clean-1", "agent-dirty-2"]), run_fn=git)
        assert len([call for call in git.mutations if call[0] == "worktree"]) == 1
        assert "KEEP" in capsys.readouterr().out
        assert exit_code != 0

    def test_a_duplicated_name_is_reaped_and_printed_once(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake = _FakeGit(_TWO_CLEAN_LISTING)
        exit_code = _reap(_args(reap=True, only=["agent-clean-1", "agent-clean-1"]), run_fn=fake)
        assert len([call for call in fake.mutations if call[0] == "worktree"]) == 1
        assert capsys.readouterr().out.count("REAPED") == 1
        assert exit_code == 0

    def test_an_unknown_name_with_no_agent_worktrees_exits_one(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake = _FakeGit("worktree /repo\nHEAD aaa\nbranch refs/heads/main\n")
        exit_code = _reap(_args(reap=True, only=["agent-typo-9"]), run_fn=fake)
        assert exit_code == 1
        assert "No agent worktree named 'agent-typo-9'" in capsys.readouterr().out

    def test_a_bare_string_is_rejected_not_matched_by_substring(self, git: _FakeGit) -> None:
        with pytest.raises(TypeError):
            _reap(_args(reap=True, only="agent-clean-1"), run_fn=git)
        assert git.mutations == []

    def test_a_longer_name_never_selects_a_shorter_worktree(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = _reap(_args(reap=True, only=["agent-clean-12"]), run_fn=git)
        assert git.mutations == []
        assert exit_code == 1

    def test_a_single_name_is_unchanged(self, capsys: pytest.CaptureFixture[str]) -> None:
        fake = _FakeGit(_TWO_CLEAN_LISTING)
        exit_code = _reap(_args(reap=True, only=["agent-clean-2"]), run_fn=fake)
        removed = [call for call in fake.mutations if call[0] == "worktree"]
        assert len(removed) == 1
        assert "agent-clean-2" in removed[0][2]
        assert exit_code == 0


class TestTheExitCode:
    def test_zero_when_nothing_is_refused(self, capsys: pytest.CaptureFixture[str]) -> None:
        class _AllClean(_FakeGit):
            def __call__(
                self, cwd: Path, *args: str, **kw: object
            ) -> subprocess.CompletedProcess[str]:
                if args[0] == "status":
                    return subprocess.CompletedProcess([], 0, "", "")
                if args[0] in {"rev-list"}:
                    return subprocess.CompletedProcess([], 0, "0\n", "")
                if args[0] == "cherry":
                    return subprocess.CompletedProcess([], 0, "", "")
                return super().__call__(cwd, *args, **kw)

        assert _reap(_args(), run_fn=_AllClean()) == 0

    def test_nonzero_when_something_needs_a_human(
        self, git: _FakeGit, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The refusals are the actionable output, so they must be visible."""
        assert _reap(_args(), run_fn=git) == 1
