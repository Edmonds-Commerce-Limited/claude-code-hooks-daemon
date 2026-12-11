"""``scratch-sweep worktrees`` and the worktree review request/apply (issue #608 step 4).

Real repositories; the sources are a small stand-in for the CLI's, so every pass runs
exactly as the verb runs it, with no human step anywhere.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from tests.support.scratch_tree import GitProject, build_git_project, git

from claude_code_hooks_daemon.core.scratch_liveness import ProcessCwdReading
from claude_code_hooks_daemon.core.scratch_review import (
    DECISION_ARCHIVE,
    WORKTREE_ROOT,
    EntryDecision,
    ReviewStore,
    ReviewVerdict,
)
from claude_code_hooks_daemon.daemon import scratch_worktrees_cli
from claude_code_hooks_daemon.daemon.cli import (
    build_parser,
    cmd_scratch_sweep,
    run_scratch_sweep_apply_step,
)
from claude_code_hooks_daemon.daemon.scratch_worktrees_cli import (
    run_worktree_apply,
    run_worktree_request,
    run_worktrees,
)


@dataclass
class _Sources:
    repo: Path
    max_inodes: int = 100_000
    cwds_map: dict[int, Path] = field(default_factory=dict)

    @property
    def store_path(self) -> Path:
        return self.repo / "untracked" / "scratch-archive"

    def wall_clock(self) -> float:
        return datetime.datetime.now(datetime.UTC).timestamp()

    def now(self) -> datetime.datetime:
        return datetime.datetime.now(datetime.UTC)

    def retention_hours(self) -> dict[str, float]:
        return {"DISPOSABLE": 1.0, "UNCERTAIN": 2.0}

    def cwds(self) -> ProcessCwdReading:
        return ProcessCwdReading(self.cwds_map, ())


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    return build_git_project(tmp_path)


def _wt(gp: GitProject, name: str, *, dirty: bool = False) -> Path:
    target = gp.project / "untracked" / name
    git(gp.project, "worktree", "add", "-q", "--detach", str(target))
    if dirty:
        (target / "draft.txt").write_text("work\n")
    return target


def _store(gp: GitProject) -> ReviewStore:
    return ReviewStore(gp.project / "untracked" / "scratch-review")


class TestWorktreesPass:
    def test_apply_removes_proven_and_names_the_request_for_the_rest(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        clean = _wt(gp, "wt1")
        dirty = _wt(gp, "wt2", dirty=True)
        assert run_worktrees(_Sources(gp.project), apply=True) == 0
        out = capsys.readouterr().out
        assert not clean.exists()
        assert (dirty / "draft.txt").exists()
        assert "[1/2]" in out and "[2/2]" in out
        assert "scratch-sweep request --worktree wt2" in out
        assert "human" not in out.lower()

    def test_a_dry_run_changes_nothing(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        clean = _wt(gp, "wt1")
        assert run_worktrees(_Sources(gp.project), apply=False) == 0
        assert clean.exists()
        assert "would remove" in capsys.readouterr().out

    def test_a_live_process_keeps_it(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        clean = _wt(gp, "wt1")
        sources = _Sources(gp.project, cwds_map={4242: clean / "src"})
        assert run_worktrees(sources, apply=True) == 0
        assert clean.exists()
        assert "4242" in capsys.readouterr().out


class TestReviewedWorktree:
    def test_request_then_apply_archives_restorably(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dirty = _wt(gp, "wt2", dirty=True)
        sources = _Sources(gp.project)
        store = _store(gp)
        assert run_worktree_request(sources, store, ["wt2"], "abandoned agent copy") == 0
        prompt = capsys.readouterr().out
        assert str(dirty) in prompt
        request_id = prompt.split("nonce ", 1)[1].split("\n", 1)[0]
        request = store.read_request(request_id)
        assert request is not None and request.root == WORKTREE_ROOT
        store.create_verdict(
            ReviewVerdict(
                request_id=request_id,
                decisions=(EntryDecision("wt2", DECISION_ARCHIVE, "a stale copy"),),
                session_id="s",
                agent_id="a",
                models=("claude-opus-5-5",),
                reply_sha256="0" * 64,
                recorded_at=0.0,
            )
        )
        assert run_worktree_apply(sources, store, request, frozenset({"wt2"})) == 0
        out = capsys.readouterr().out
        assert not dirty.exists()
        assert "restore" in out
        assert store.read_applied(request_id) is not None
        assert str(dirty) not in git(gp.project, "worktree", "list", "--porcelain")

    def test_request_refuses_a_proven_worktree(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _wt(gp, "wt1")
        assert run_worktree_request(_Sources(gp.project), _store(gp), ["wt1"], "why") == 1
        assert "worktrees --apply" in capsys.readouterr().err

    def test_request_refuses_an_unknown_id(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert run_worktree_request(_Sources(gp.project), _store(gp), ["nope"], "why") == 1
        assert "nope" in capsys.readouterr().err

    def test_apply_refuses_a_replaced_worktree(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _wt(gp, "wt2", dirty=True)
        sources = _Sources(gp.project)
        store = _store(gp)
        run_worktree_request(sources, store, ["wt2"], "stale")
        request_id = capsys.readouterr().out.split("nonce ", 1)[1].split("\n", 1)[0]
        request = store.read_request(request_id)
        assert request is not None
        git(gp.project, "worktree", "remove", "--force", str(gp.project / "untracked" / "wt2"))
        _wt(gp, "wt2", dirty=True)
        run_worktree_apply(sources, store, request, frozenset({"wt2"}))
        assert (gp.project / "untracked" / "wt2" / "draft.txt").exists()
        assert "not the worktree" in capsys.readouterr().out


class TestVerbWiring:
    def test_the_verb_removes_proven_and_requests_the_rest(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
        clean = _wt(gp, "wt1")
        _wt(gp, "wt2", dirty=True)
        args = build_parser().parse_args(["scratch-sweep", "worktrees", "--apply"])
        args.project_root = gp.project
        assert cmd_scratch_sweep(args, process_cwds=dict) == 0
        assert not clean.exists()
        args = build_parser().parse_args(
            ["scratch-sweep", "request", "--worktree", "wt2", "--reason", "stale copy"]
        )
        args.project_root = gp.project
        assert cmd_scratch_sweep(args, process_cwds=dict) == 0
        captured = capsys.readouterr()
        assert "[scratch-sweep review] nonce" in captured.out
        assert "apply --reviewed" in captured.err


class TestHousekeepingPass:
    def test_the_apply_step_removes_proven_worktrees_and_lists_the_rest(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
        clean = _wt(gp, "wt1")
        dirty = _wt(gp, "wt2", dirty=True)
        run_scratch_sweep_apply_step(gp.project, process_cwds=dict)
        out = capsys.readouterr().out
        assert not clean.exists()
        assert (dirty / "draft.txt").exists()
        assert "scratch-sweep request --worktree wt2" in out


def _elsewhere() -> dict[int, Path]:
    return {1: Path("/elsewhere")}


class TestHousekeepingPassFailure:
    def test_an_error_in_the_worktree_pass_is_reported_and_the_sweep_goes_on(
        self,
        gp: GitProject,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)

        def broken(*_args: object, **_kwargs: object) -> int:
            raise OSError("proc unreadable")

        monkeypatch.setattr(scratch_worktrees_cli, "run_worktrees", broken)
        assert run_scratch_sweep_apply_step(gp.project, process_cwds=_elsewhere) == 0
        captured = capsys.readouterr()
        assert "worktree pass failed" in captured.err
        assert "proc unreadable" in captured.err
        assert "removed 0 entries" in captured.out

    def test_a_refused_worktree_pass_is_reported(
        self,
        gp: GitProject,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
        monkeypatch.setattr(scratch_worktrees_cli, "run_worktrees", lambda *a, **k: 1)
        assert run_scratch_sweep_apply_step(gp.project, process_cwds=_elsewhere) == 0
        captured = capsys.readouterr()
        assert "worktree pass failed" in captured.err
        assert "removed 0 entries" in captured.out


class TestReattachVerb:
    def test_a_folder_with_no_manifest_is_refused(
        self, gp: GitProject, capsys: pytest.CaptureFixture[str]
    ) -> None:
        (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
        (gp.project / "untracked" / "wt9").mkdir(parents=True)
        args = build_parser().parse_args(
            ["scratch-sweep", "worktrees", "--reattach", "untracked/wt9"]
        )
        args.project_root = gp.project
        assert cmd_scratch_sweep(args, process_cwds=dict) == 1
        assert "manifest" in capsys.readouterr().err
