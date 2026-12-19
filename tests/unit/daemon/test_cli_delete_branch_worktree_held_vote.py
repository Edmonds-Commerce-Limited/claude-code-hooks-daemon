"""A voted removal of a branch a linked worktree holds (GitHub #816, #833).

After a no-value vote approves the removal, the delete refused for ever while a linked
worktree had the branch checked out, and ``worktree-reap`` ignores votes. The voted
delete now detaches a CLEAN and IDLE holder at the proven tip and deletes; a holder that
is dirty or in use is refused and named, and a delete that fails after the detach puts
the worktree back on its branch.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from tests.unit.core.test_branch_reject import _git, _issue, _tip, config, repo

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core import branch_delete_decision
from claude_code_hooks_daemon.core.branch_reject import RejectStore, read_ledger
from claude_code_hooks_daemon.daemon import branch_safety
from claude_code_hooks_daemon.daemon.cli import cmd_delete_branch
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir

__all__ = ["config", "repo"]


@pytest.fixture
def project(repo: Path) -> Path:
    """The reject-test repository, made a daemon project so the CLI accepts it."""
    (repo / ".claude" / "hooks-daemon").mkdir(parents=True)
    return repo


@pytest.fixture
def store(project: Path, config: BranchRejectConfig) -> RejectStore:
    return RejectStore(project / config.state_dir)


@pytest.fixture(autouse=True)
def readable_process_table(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real process table, minus the processes the test runner cannot read.

    The in-use judgement counts an unreadable process as one that may sit in the holder,
    so as a non-root user (CI's runner) every holder read as in use and every delete
    here was refused. Root reads everything. These tests are about the voted delete, so
    the reading keeps every real working directory (``_process_in``'s child still holds
    its worktree) and drops only the unreadable pids, which depend on who runs pytest.
    """
    from claude_code_hooks_daemon.core import scratch_liveness

    real = scratch_liveness.read_process_cwds

    def readable(**kwargs: Any) -> scratch_liveness.ProcessCwdReading:
        return dataclasses.replace(real(**kwargs), unreadable=())

    monkeypatch.setattr(scratch_liveness, "read_process_cwds", readable)


@pytest.fixture
def holder(project: Path, tmp_path: Path) -> Path:
    """A linked worktree with ``feat`` checked out."""
    path = tmp_path / "holder"
    _git(project, "worktree", "add", "-q", str(path), "feat")
    return path


def _args(repo: Path, **overrides: Any) -> argparse.Namespace:
    defaults: dict[str, Any] = {
        "project_root": repo,
        "branches": ["feat"],
        "protected_ref": None,
        "dry_run": False,
        "format": "text",
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def _exists(repo: Path) -> bool:
    return bool(_git(repo, "for-each-ref", "refs/heads/feat").strip())


def _head_branch(worktree: Path) -> str:
    """The branch a worktree is on; an empty string when HEAD is detached."""
    result = subprocess.run(
        ["git", "-C", str(worktree), "symbolic-ref", "--quiet", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def _vote(project: Path, store: RejectStore) -> None:
    _issue(project, store, issued_at=time.time() - 60)


@contextmanager
def _process_in(path: Path) -> Iterator[int]:
    """A running child whose working directory is ``path``; yields its pid for the block."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=path)
    try:
        deadline = time.time() + 5
        while time.time() < deadline and not (Path("/proc") / str(child.pid) / "cwd").exists():
            time.sleep(0.01)
        yield child.pid
    finally:
        child.kill()
        child.wait()


class TestVotedDeleteOfAHeldBranch:
    def test_a_clean_idle_holder_is_detached_at_the_tip_and_the_branch_deleted(
        self, project: Path, store: RejectStore, holder: Path, config: BranchRejectConfig
    ) -> None:
        tip = _tip(project)
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 0
        assert not _exists(project)
        assert _head_branch(holder) == ""
        assert _git(holder, "rev-parse", "HEAD").strip() == tip
        (line,) = read_ledger(project / config.ledger_path)
        assert line.tip == tip

    def test_a_dirty_holder_is_refused_and_named_and_nothing_changes(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        config: BranchRejectConfig,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        (holder / "src" / "feature.py").write_text("x = 2\n", encoding="utf-8")
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 1
        err = capsys.readouterr().err
        assert str(holder) in err
        assert "dirty" in err
        assert _exists(project)
        assert _head_branch(holder) == "feat"
        assert read_ledger(project / config.ledger_path) == []

    def test_a_staged_change_in_the_holder_is_refused(
        self, project: Path, store: RejectStore, holder: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (holder / "new.txt").write_text("n\n", encoding="utf-8")
        _git(holder, "add", "new.txt")
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 1
        assert str(holder) in capsys.readouterr().err
        assert _exists(project)
        assert _head_branch(holder) == "feat"

    def test_a_holder_with_a_process_inside_is_refused_and_named(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        config: BranchRejectConfig,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _vote(project, store)
        with _process_in(holder):
            assert cmd_delete_branch(_args(project)) == 1
        err = capsys.readouterr().err
        assert str(holder) in err
        assert "in use" in err
        assert _exists(project)
        assert _head_branch(holder) == "feat"
        assert read_ledger(project / config.ledger_path) == []

    def test_the_refusal_names_the_holding_process_and_the_dry_run_reports_it_too(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _vote(project, store)
        with _process_in(holder) as pid:
            assert cmd_delete_branch(_args(project, dry_run=True, format="json")) == 1
            dry = json.loads(capsys.readouterr().out)
            assert cmd_delete_branch(_args(project, dry_run=True)) == 1
            dry_text = capsys.readouterr().err
            assert cmd_delete_branch(_args(project)) == 1
            real = capsys.readouterr().err
        assert dry["refused"] is True
        assert dry["blockers"] != []
        assert f"process {pid} " in "".join(dry["blockers"])
        program = Path(sys.executable).name
        assert f"process {pid} ({program})" in "".join(dry["blockers"])
        assert "time.sleep" not in "".join(dry["blockers"])
        assert f"process {pid} " in dry_text
        assert f"process {pid} ({program})" in real
        assert "time.sleep" not in real
        assert _exists(project)
        assert _head_branch(holder) == "feat"

    def test_a_recorded_background_command_is_named_in_the_refusal(
        self, project: Path, store: RejectStore, holder: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        records = get_untracked_dir(project) / "background-processes.jsonl"
        records.parent.mkdir(parents=True, exist_ok=True)
        records.write_text(
            json.dumps({"command": f"gh run watch {holder}", "recorded_at": time.time()}) + "\n",
            encoding="utf-8",
        )
        _vote(project, store)
        assert cmd_delete_branch(_args(project, dry_run=True)) == 1
        err = capsys.readouterr().err
        assert "a background command (gh) names it" in err
        assert "run watch" not in err

    def test_a_recorded_background_command_naming_the_holder_is_refused(
        self, project: Path, store: RejectStore, holder: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        records = get_untracked_dir(project) / "background-processes.jsonl"
        records.parent.mkdir(parents=True, exist_ok=True)
        records.write_text(
            json.dumps({"command": f"make test -C {holder}", "recorded_at": time.time()}) + "\n",
            encoding="utf-8",
        )
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 1
        err = capsys.readouterr().err
        assert str(holder) in err
        assert "in use" in err
        assert _exists(project)
        assert _head_branch(holder) == "feat"

    def test_a_delete_that_fails_after_the_detach_reattaches_the_worktree(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        seen: list[str] = []

        def refuse(_repo: Path, _name: str, _tip: str) -> str:
            seen.append(_head_branch(holder))
            return "git said no"

        monkeypatch.setattr(branch_safety, "delete_local_branch", refuse)
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 1
        assert seen == [""]
        assert _exists(project)
        assert _head_branch(holder) == "feat"
        assert "git said no" in capsys.readouterr().err

    def test_without_a_vote_a_held_branch_is_refused_as_before(
        self, project: Path, holder: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_delete_branch(_args(project)) == 1
        err = capsys.readouterr().err
        assert "is checked out in a linked worktree" in err
        assert "no-value route refused" in err
        assert _exists(project)
        assert _head_branch(holder) == "feat"

    def test_the_main_checkout_holding_the_branch_is_still_refused(
        self, project: Path, store: RejectStore, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _git(project, "switch", "-q", "feat")
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 1
        assert _exists(project)
        assert _head_branch(project) == "feat"
        capsys.readouterr()

    def test_a_dry_run_changes_nothing(
        self, project: Path, store: RejectStore, holder: Path, config: BranchRejectConfig
    ) -> None:
        _vote(project, store)
        assert cmd_delete_branch(_args(project, dry_run=True)) == 0
        assert _exists(project)
        assert _head_branch(holder) == "feat"
        assert read_ledger(project / config.ledger_path) == []


class TestUnreadableProcessesWarnInsteadOfRefusing:
    """GitHub #868: a pid whose working directory cannot be read is named, not a refusal."""

    @pytest.fixture
    def unreadable(self, monkeypatch: pytest.MonkeyPatch) -> int:
        from claude_code_hooks_daemon.core import scratch_liveness

        real = scratch_liveness.read_process_cwds
        pid = 2_000_000_001

        def with_unreadable(**kwargs: Any) -> scratch_liveness.ProcessCwdReading:
            return dataclasses.replace(real(**kwargs), unreadable=(pid,))

        monkeypatch.setattr(scratch_liveness, "read_process_cwds", with_unreadable)
        return pid

    def test_the_delete_goes_ahead_and_warns_naming_the_pid(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        unreadable: int,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 0
        captured = capsys.readouterr()
        assert not _exists(project)
        assert _head_branch(holder) == ""
        assert f"WARNING: process {unreadable} could not be read" in captured.err

    def test_a_dry_run_warns_too_and_json_carries_the_warning(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        unreadable: int,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _vote(project, store)
        assert cmd_delete_branch(_args(project, dry_run=True, format="json")) == 0
        report = json.loads(capsys.readouterr().out)
        assert report["refused"] is False
        assert any(str(unreadable) in warning for warning in report["warnings"])
        assert _exists(project)

    def test_a_readable_process_inside_still_refuses_beside_an_unreadable_one(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        unreadable: int,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _vote(project, store)
        with _process_in(holder) as pid:
            assert cmd_delete_branch(_args(project)) == 1
        assert f"process {pid} " in capsys.readouterr().err
        assert _exists(project)

    def test_an_unreadable_background_record_still_refuses(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        unreadable: int,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        records = get_untracked_dir(project) / "background-processes.jsonl"
        records.parent.mkdir(parents=True, exist_ok=True)
        records.write_text("{not json\n", encoding="utf-8")
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 1
        assert _exists(project)
        assert _head_branch(holder) == "feat"
        capsys.readouterr()

    def test_an_empty_process_map_still_refuses(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        from claude_code_hooks_daemon.core import scratch_liveness

        monkeypatch.setattr(
            scratch_liveness,
            "read_process_cwds",
            lambda **_kwargs: scratch_liveness.ProcessCwdReading(cwds={}, unreadable=(7,)),
        )
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 1
        assert "no process working directory could be read" in capsys.readouterr().err
        assert _exists(project)


class TestUndoDetachNote:
    """The one undo the hygiene routes share (GitHub #833)."""

    def test_a_detached_worktree_is_put_back_on_its_branch(
        self, project: Path, holder: Path
    ) -> None:
        from claude_code_hooks_daemon.core.branch_delete_decision import undo_detach_note

        tip = _git(holder, "rev-parse", "HEAD").strip()
        _git(holder, "switch", "-q", "--detach")
        assert "put back on feat" in undo_detach_note(holder, "feat", tip)
        assert _head_branch(holder) == "feat"

    def test_a_failed_undo_says_so(self, project: Path, holder: Path) -> None:
        from claude_code_hooks_daemon.core.branch_delete_decision import undo_detach_note

        tip = _git(holder, "rev-parse", "HEAD").strip()
        _git(holder, "switch", "-q", "--detach")
        assert "could not be put back" in undo_detach_note(holder, "no-such-branch", tip)
        assert _head_branch(holder) == ""

    def test_a_commit_made_on_the_detached_head_is_not_abandoned(
        self, project: Path, holder: Path
    ) -> None:
        from claude_code_hooks_daemon.core.branch_delete_decision import undo_detach_note

        tip = _git(holder, "rev-parse", "HEAD").strip()
        _git(holder, "switch", "-q", "--detach")
        _git(holder, "commit", "-q", "--allow-empty", "-m", "made while detached")
        new_head = _git(holder, "rev-parse", "HEAD").strip()
        note = undo_detach_note(holder, "feat", tip)
        assert "moved on after the detach" in note
        assert "left as it is" in note
        assert _head_branch(holder) == ""
        assert _git(holder, "rev-parse", "HEAD").strip() == new_head

    def test_a_worktree_moved_to_another_branch_is_not_moved_back(
        self, project: Path, holder: Path
    ) -> None:
        from claude_code_hooks_daemon.core.branch_delete_decision import undo_detach_note

        tip = _git(holder, "rev-parse", "HEAD").strip()
        _git(holder, "switch", "-q", "--detach")
        _git(holder, "switch", "-q", "-c", "elsewhere")
        note = undo_detach_note(holder, "feat", tip)
        assert "moved on after the detach" in note
        assert _head_branch(holder) == "elsewhere"

    def test_an_unknown_detach_tip_leaves_the_worktree_as_it_is(
        self, project: Path, holder: Path
    ) -> None:
        from claude_code_hooks_daemon.core.branch_delete_decision import reattach_worktree

        _git(holder, "switch", "-q", "--detach")
        failure = reattach_worktree(holder, "feat", None)
        assert failure is not None and "left as it is" in failure
        assert _head_branch(holder) == ""


class TestTheVotedDeleteNeverLeavesAHalfState:
    def test_an_untracked_file_in_the_holder_refuses_the_detach(
        self, project: Path, store: RejectStore, holder: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (holder / "notes.txt").write_text("keep me\n", encoding="utf-8")
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 1
        err = capsys.readouterr().err
        assert str(holder) in err
        assert "dirty" in err
        assert _exists(project)
        assert _head_branch(holder) == "feat"

    def test_an_exception_after_the_detach_leaves_the_worktree_on_its_branch(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def explode(_repo: Path, _name: str, _tip: str) -> str:
            raise OSError("git timed out")

        monkeypatch.setattr(branch_safety, "delete_local_branch", explode)
        _vote(project, store)
        with pytest.raises(OSError, match="git timed out"):
            cmd_delete_branch(_args(project))
        assert _exists(project)
        assert _head_branch(holder) == "feat"

    def test_the_branch_moving_between_the_proof_and_the_detach_refuses(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        real = branch_safety.judge_worktree_holder
        calls: list[int] = []

        def then_commit(repo: Path, path: Path) -> branch_delete_decision.HolderJudgement:
            result = real(repo, path)
            calls.append(1)
            if len(calls) == 2:
                (path / "late.txt").write_text("late\n", encoding="utf-8")
                _git(path, "add", "late.txt")
                _git(path, "commit", "-q", "-m", "late")
            return result

        monkeypatch.setattr(branch_safety, "judge_worktree_holder", then_commit)
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 1
        assert "moved since it was proven" in capsys.readouterr().err
        assert _exists(project)
        assert _head_branch(holder) == "feat"

    def test_a_vote_covering_an_older_tip_of_a_held_branch_refuses(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        config: BranchRejectConfig,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _vote(project, store)
        (holder / "later.txt").write_text("later\n", encoding="utf-8")
        _git(holder, "add", "later.txt")
        _git(holder, "commit", "-q", "-m", "later")
        assert cmd_delete_branch(_args(project)) == 1
        assert "no-value route refused" in capsys.readouterr().err
        assert _exists(project)
        assert _head_branch(holder) == "feat"
        assert read_ledger(project / config.ledger_path) == []

    def test_a_failed_reattach_is_reported_on_stderr(
        self,
        project: Path,
        store: RejectStore,
        holder: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(branch_safety, "delete_local_branch", lambda *_a: "git said no")
        monkeypatch.setattr(
            branch_delete_decision, "reattach_worktree", lambda *_a: "could not switch back"
        )
        _vote(project, store)
        assert cmd_delete_branch(_args(project)) == 1
        err = capsys.readouterr().err
        assert "git said no" in err
        assert "could not switch back" in err
