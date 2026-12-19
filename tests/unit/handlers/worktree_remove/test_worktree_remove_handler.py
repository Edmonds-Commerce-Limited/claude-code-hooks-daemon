"""Tests for WorktreeRemoveHandler (Plan 00188).

Because the daemon now OWNS worktree creation (real git worktrees), it also
cleans them up on WorktreeRemove so ``git worktree list`` never accumulates
stale registrations. WorktreeRemove is a side-effect event — an empty ``{}``
response is safe — so the handler never blocks and never fails the event.

Claude Code's exact WorktreeRemove payload was not observed (it did not fire for
a Task-tool worktree), so the handler is deliberately payload-defensive:

- ALWAYS ``git worktree prune`` (path-independent; only removes registrations
  whose directories are already gone — never touches a live worktree).
- ADDITIONALLY ``git worktree remove <path>`` (never forced) when the payload carries a
  recognisable worktree path that still exists.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.event import EventType
from claude_code_hooks_daemon.core.hook_result import HookResult
from claude_code_hooks_daemon.core.worktree_side import (
    PruneOutcome,
    mark_origin,
    spare_lock_reason,
)
from claude_code_hooks_daemon.handlers.worktree_remove import worktree_remove_handler as wrh
from claude_code_hooks_daemon.handlers.worktree_remove.worktree_remove_handler import (
    WorktreeRemoveHandler,
)


def _init_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@t.t"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "t"], check=True)
    (root / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True)


def _add_worktree(root: Path, name: str) -> Path:
    wt = root / ".claude" / "worktrees" / name
    wt.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "-C", str(root), "worktree", "add", "-b", name, str(wt)],
        check=True,
        capture_output=True,
        text=True,
    )
    return wt


def _worktree_list(root: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "worktree", "list"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    _init_repo(root)
    return root


class TestInitialisation:
    def test_config_key(self) -> None:
        assert WorktreeRemoveHandler().config_key == "worktree_remove"

    def test_matches_all_events(self) -> None:
        handler = WorktreeRemoveHandler()
        assert handler.matches({"hook_event_name": EventType.WORKTREE_REMOVE.value}) is True


class TestHandle:
    def test_returns_empty_hook_result(self, repo: Path) -> None:
        handler = WorktreeRemoveHandler()
        result = handler.handle({"cwd": str(repo)})
        assert isinstance(result, HookResult)
        assert result.to_json(EventType.WORKTREE_REMOVE.value) == {}

    def test_prunes_deleted_worktree_registration(self, repo: Path) -> None:
        wt = _add_worktree(repo, "gone-abc123")
        mark_origin(wt, repo)
        assert wt.name in _worktree_list(repo)
        # Simulate Claude Code deleting the directory but leaving the registration
        shutil.rmtree(wt)
        WorktreeRemoveHandler().handle({"cwd": str(repo)})
        assert wt.name not in _worktree_list(repo)

    def test_spares_a_deleted_registration_with_no_origin_marker(self, repo: Path) -> None:
        # Plan 00646 Task 1.2: without proof this side made it, the record may
        # be live on the other side of a shared checkout.
        wt = _add_worktree(repo, "unmarked-abc123")
        shutil.rmtree(wt)
        WorktreeRemoveHandler().handle({"cwd": str(repo)})
        assert wt.name in _worktree_list(repo)
        assert "locked" not in _worktree_list(repo)

    def test_spares_a_record_live_on_the_other_side(self, repo: Path) -> None:
        wt = _add_worktree(repo, "far-abc123")
        recorded = f"/nonexistent-root/.claude/worktrees/{wt.name}"
        (wt / ".git").write_text(f"gitdir: /nonexistent-root/.git/worktrees/{wt.name}\n")
        (repo / ".git" / "worktrees" / wt.name / "gitdir").write_text(f"{recorded}/.git\n")
        WorktreeRemoveHandler().handle({"cwd": str(repo)})
        assert recorded in _worktree_list(repo)

    def test_a_stale_spare_lock_never_blocks_the_owning_sides_removal(self, repo: Path) -> None:
        wt = _add_worktree(repo, "spare-locked-abc123")
        subprocess.run(
            [
                *("git", "-C", str(repo), "worktree", "lock", "--reason"),
                spare_lock_reason(Path("/nonexistent-root")),
                str(wt),
            ],
            check=True,
        )
        WorktreeRemoveHandler().handle({"cwd": str(repo), "worktree_path": str(wt)})
        assert not wt.exists()
        assert wt.name not in _worktree_list(repo)

    def test_a_kept_worktree_still_carries_its_spare_lock(self, repo: Path) -> None:
        wt = _add_worktree(repo, "spare-kept-abc123")
        (wt / "untracked" / "scratch").mkdir(parents=True)
        (wt / "untracked" / "scratch" / "note.md").write_text("mine\n", encoding="utf-8")
        subprocess.run(
            [
                *("git", "-C", str(repo), "worktree", "lock", "--reason"),
                spare_lock_reason(Path("/nonexistent-root")),
                str(wt),
            ],
            check=True,
        )
        WorktreeRemoveHandler().handle({"cwd": str(repo), "worktree_path": str(wt)})
        assert (wt / "untracked" / "scratch" / "note.md").exists()
        listing = subprocess.run(
            ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        block = next(b for b in listing.split("\n\n") if str(wt) in b)
        assert "locked" in block

    def test_the_prune_fits_the_one_metadata_slot(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Review finding: the sparing prune gets the slot the bare prune had.
        seen: list[tuple[float, float]] = []

        def fake(cwd: Path, *, timeout: float, deadline: float) -> PruneOutcome:
            seen.append((timeout, deadline - time.monotonic()))
            return PruneOutcome(pruned=True)

        monkeypatch.setattr(wrh, "prune_sparing_other_side", fake)
        WorktreeRemoveHandler().handle({"cwd": str(repo)})
        assert len(seen) == 1
        timeout, window = seen[0]
        assert timeout <= Timeout.GIT_BRANCH_METADATA_MAX
        assert window <= timeout

    def test_another_lock_still_holds_the_worktree(self, repo: Path) -> None:
        wt = _add_worktree(repo, "owner-locked-abc123")
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "lock", "--reason", "owner hold", str(wt)],
            check=True,
        )
        WorktreeRemoveHandler().handle({"cwd": str(repo), "worktree_path": str(wt)})
        assert wt.exists()

    def test_removes_worktree_when_path_given(self, repo: Path) -> None:
        wt = _add_worktree(repo, "live-def456")
        assert wt.exists()
        WorktreeRemoveHandler().handle({"cwd": str(repo), "worktree_path": str(wt)})
        assert not wt.exists()
        assert wt.name not in _worktree_list(repo)

    def test_leaves_unrelated_live_worktree_untouched(self, repo: Path) -> None:
        keep = _add_worktree(repo, "keep-me-111")
        WorktreeRemoveHandler().handle({"cwd": str(repo)})
        assert keep.exists()
        assert keep.name in _worktree_list(repo)

    def test_missing_cwd_is_clean_noop(self) -> None:
        # No cwd / not a repo: must not raise.
        result = WorktreeRemoveHandler().handle({})
        assert result.to_json(EventType.WORKTREE_REMOVE.value) == {}

    def test_nonexistent_path_is_clean_noop(self, repo: Path) -> None:
        result = WorktreeRemoveHandler().handle(
            {"cwd": str(repo), "worktree_path": str(repo / ".claude/worktrees/nope")}
        )
        assert result.to_json(EventType.WORKTREE_REMOVE.value) == {}


# --- Plan 00558 Task 3.2: lossless removal, then delete the proven-merged branch ---

_ELIGIBLE = "fix-auth-1a2b3c4d"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def main_repo(tmp_path: Path) -> Path:
    root = tmp_path / "main-repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@t.t")
    _git(root, "config", "user.name", "t")
    (root / ".gitignore").write_text("untracked/\n.claude/worktrees/\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _handler() -> WorktreeRemoveHandler:
    handler = WorktreeRemoveHandler()
    handler._branches = BranchesConfig(default="main")
    return handler


def _work(root: Path, name: str, *, merge: bool) -> Path:
    wt = _add_worktree(root, name)
    (wt / f"{name}.txt").write_text("work\n", encoding="utf-8")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-q", "-m", f"work on {name}")
    if merge:
        _git(root, "merge", "-q", "--no-ff", "-m", f"Merge {name}", name)
    return wt


def _has_branch(root: Path, name: str) -> bool:
    return bool(_git(root, "branch", "--list", name).strip())


class TestBranchCleanup:
    def test_a_merged_worktree_create_branch_is_deleted(self, main_repo: Path) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert not wt.exists()
        assert not _has_branch(main_repo, _ELIGIBLE)

    def test_an_unmerged_branch_is_kept_for_the_sweep(self, main_repo: Path) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=False)
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert not wt.exists()
        assert _has_branch(main_repo, _ELIGIBLE)

    def test_a_hand_named_merged_branch_is_kept(self, main_repo: Path) -> None:
        wt = _work(main_repo, "feature-x", merge=True)
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert not wt.exists()
        assert _has_branch(main_repo, "feature-x")

    def test_an_exempt_branch_is_kept(self, main_repo: Path) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        handler = _handler()
        handler._branches = BranchesConfig(default="main", exempt=["fix-*"])
        handler.handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert _has_branch(main_repo, _ELIGIBLE)

    def test_a_worktree_create_route_record_makes_a_hand_name_eligible(
        self, main_repo: Path
    ) -> None:
        wt = _work(main_repo, "feature-y", merge=True)
        _git(main_repo, "config", "branch.feature-y.hooksDaemonRoute", "worktree_create")
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert not _has_branch(main_repo, "feature-y")

    def test_another_route_record_keeps_a_worktree_create_shaped_name(
        self, main_repo: Path
    ) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        _git(main_repo, "config", f"branch.{_ELIGIBLE}.hooksDaemonRoute", "switch")
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert _has_branch(main_repo, _ELIGIBLE)

    def test_no_record_falls_back_to_the_name_shape(self, main_repo: Path) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        assert not _git(main_repo, "config", "--list").count("hooksdaemonroute")
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert not _has_branch(main_repo, _ELIGIBLE)

    def test_a_detached_worktree_is_removed_and_no_branch_touched(self, main_repo: Path) -> None:
        wt = main_repo / ".claude" / "worktrees" / "detached"
        _git(main_repo, "worktree", "add", "--detach", str(wt))
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert not wt.exists()
        assert _has_branch(main_repo, "main")


class TestDetachedHeadKept:
    def test_a_detached_worktree_with_commits_no_ref_holds_is_kept(
        self, main_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        wt = main_repo / ".claude" / "worktrees" / "detached"
        _git(main_repo, "worktree", "add", "--detach", str(wt))
        (wt / "orphan.txt").write_text("work\n", encoding="utf-8")
        _git(wt, "add", "-A")
        _git(wt, "commit", "-q", "-m", "orphan work")
        with caplog.at_level("WARNING"):
            _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert wt.exists()
        assert "orphan" in caplog.text


class TestLosslessRemoval:
    def test_scratch_notes_keep_the_worktree(
        self, main_repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        notes = wt / "untracked" / "scratch" / "notes.md"
        notes.parent.mkdir(parents=True)
        notes.write_text("my notes\n", encoding="utf-8")
        with caplog.at_level("WARNING"):
            _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert notes.read_text(encoding="utf-8") == "my notes\n"
        assert _has_branch(main_repo, _ELIGIBLE)
        assert "untracked/scratch/" in caplog.text

    def test_a_status_timeout_keeps_the_worktree_and_is_not_called_a_loss(
        self,
        main_repo: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        from claude_code_hooks_daemon.core import branch_cleanup
        from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT

        real = branch_cleanup.run_git

        def fake(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if args and args[0] == "status":
                return subprocess.CompletedProcess(["git", *args], GIT_TIMED_OUT, "", "timed out")
            return real(cwd, *args, **kwargs)

        monkeypatch.setattr(branch_cleanup, "run_git", fake)
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        with caplog.at_level("WARNING"):
            _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert wt.exists()
        assert "could not be checked" in caplog.text
        assert "would lose: <git status timed out" not in caplog.text

    def test_a_note_written_while_containment_is_read_keeps_the_worktree(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The loss check is the last step before the (forced) removal, so a write
        # landing during the containment read is seen by it (N734).
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        notes = wt / "untracked" / "scratch" / "late.md"
        real = wrh._contained_elsewhere

        def contained_then_a_note_lands(*args: Any, **kwargs: Any) -> bool:
            found = real(*args, **kwargs)
            notes.parent.mkdir(parents=True)
            notes.write_text("late\n", encoding="utf-8")
            return found

        monkeypatch.setattr(wrh, "_contained_elsewhere", contained_then_a_note_lands)
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert notes.read_text(encoding="utf-8") == "late\n"
        assert wt.exists()

    def test_an_untracked_file_keeps_the_worktree(self, main_repo: Path) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        (wt / "new.txt").write_text("x\n", encoding="utf-8")
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert (wt / "new.txt").exists()

    def test_a_store_only_the_wide_regenerable_list_names_keeps_the_worktree(
        self, main_repo: Path
    ) -> None:
        """The removal gate is the narrow disposal list, never the wide configured one."""
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        (wt / "untracked" / "qa").mkdir(parents=True)
        (wt / "untracked" / "qa" / "out.json").write_text("{}\n", encoding="utf-8")
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert (wt / "untracked" / "qa" / "out.json").read_text(encoding="utf-8") == "{}\n"

    def test_an_unregistered_directory_is_never_removed(self, main_repo: Path) -> None:
        stray = main_repo / ".claude" / "worktrees" / "stray"
        stray.mkdir(parents=True)
        (stray / "keep.txt").write_text("x\n", encoding="utf-8")
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(stray)})
        assert (stray / "keep.txt").exists()

    def test_the_main_checkout_is_never_removed(self, main_repo: Path) -> None:
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(main_repo)})
        assert (main_repo / ".gitignore").exists()


class TestNeverForced:
    @staticmethod
    def _removes(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
        calls: list[tuple[str, ...]] = []
        real = wrh.run_git

        def spy(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if args[2:4] == ("worktree", "remove"):
                calls.append(args)
            return real(cwd, *args, **kwargs)

        monkeypatch.setattr(wrh, "run_git", spy)
        return calls

    def test_head_contained_in_another_ref_is_removed_without_force(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        calls = self._removes(monkeypatch)
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert calls and not {"--force", "-f", "-ff"} & set(calls[0])
        assert not wt.exists()

    def test_a_gate_wrongly_saying_remove_leaves_an_untracked_file_to_git(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        (wt / "unsaved.txt").write_text("never added\n", encoding="utf-8")
        monkeypatch.setattr(wrh, "removal_blockers", lambda path: ())
        calls = self._removes(monkeypatch)
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert len(calls) == 1
        assert (wt / "unsaved.txt").read_text(encoding="utf-8") == "never added\n"
        assert wt.exists()
        assert _has_branch(main_repo, _ELIGIBLE)

    def test_head_only_on_its_own_branch_is_removed_without_force(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=False)
        calls = self._removes(monkeypatch)
        _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert calls and "--force" not in calls[0]


class TestBudget:
    def test_an_exhausted_budget_reports_and_keeps_the_branch(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        clock = iter([0.0] + [1000.0] * 50)
        monkeypatch.setattr(wrh.time, "monotonic", lambda: next(clock))
        with caplog.at_level("WARNING"):
            _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert _has_branch(main_repo, _ELIGIBLE)
        assert "budget" in caplog.text


class TestBranchStepFailures:
    def test_no_default_branch_keeps_the_branch(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)
        monkeypatch.setattr(wrh, "resolve_default_branch", lambda config, repo: None)
        with caplog.at_level("WARNING"):
            _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert _has_branch(main_repo, _ELIGIBLE)
        assert "no default branch resolves" in caplog.text

    def test_unreadable_refs_keep_the_branch(
        self, main_repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        wt = _work(main_repo, _ELIGIBLE, merge=True)

        def boom(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("for-each-ref failed")

        monkeypatch.setattr(wrh, "delete_if_merged", boom)
        with caplog.at_level("WARNING"):
            _handler().handle({"cwd": str(main_repo), "worktree_path": str(wt)})
        assert _has_branch(main_repo, _ELIGIBLE)
        assert "for-each-ref failed" in caplog.text


class TestOwnRecordKept:
    """A removal deletes the worktree's own refs, so a commit only they hold keeps it."""

    @staticmethod
    def _unique_commit(repo: Path, wt: Path, ref: str) -> str:
        sha = subprocess.run(
            ["git", "-C", str(wt), "commit-tree", "-p", "HEAD", "-m", "work", "HEAD^{tree}"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        subprocess.run(["git", "-C", str(wt), "update-ref", ref, sha], check=True)
        return sha

    @pytest.mark.parametrize("ref", ["refs/worktree/keep", "refs/bisect/bad"])
    def test_a_per_worktree_ref_commit_keeps_the_worktree(
        self, repo: Path, ref: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        wt = _add_worktree(repo, "agent-own-ref")
        sha = self._unique_commit(repo, wt, ref)
        with caplog.at_level("WARNING"):
            result = WorktreeRemoveHandler().handle({"cwd": str(repo), "worktree_path": str(wt)})
        assert result.to_json(EventType.WORKTREE_REMOVE.value) == {}
        assert wt.exists()
        assert wt.name in _worktree_list(repo)
        assert "held only by its own record" in caplog.text
        subprocess.run(["git", "-C", str(wt), "cat-file", "-e", f"{sha}^{{commit}}"], check=True)

    def test_an_unreadable_record_keeps_the_worktree(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt = _add_worktree(repo, "agent-unreadable")
        monkeypatch.setattr(wrh, "unique_commit_reason", lambda *_a, **_k: "it could not be read")
        WorktreeRemoveHandler().handle({"cwd": str(repo), "worktree_path": str(wt)})
        assert wt.exists()

    def test_the_landing_targets_reach_the_unique_commit_check(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wt = _add_worktree(repo, "agent-landing")
        seen: list[Any] = []

        def record(_path: Path, _git_dir: Path, **kwargs: Any) -> str | None:
            seen.append(kwargs.get("landed_on"))
            return None

        monkeypatch.setattr(wrh, "landing_targets", lambda *_a, **_k: ["refs/heads/main"])
        monkeypatch.setattr(wrh, "unique_commit_reason", record)
        WorktreeRemoveHandler().handle({"cwd": str(repo), "worktree_path": str(wt)})
        assert seen == [["refs/heads/main"]]

    def test_a_unique_commit_check_past_its_slot_keeps_the_worktree(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The check's git calls share one slot; once spent, git answers nothing (fail closed)."""
        wt = _add_worktree(repo, "agent-slow-check")
        monkeypatch.setattr(wrh, "branch_metadata_timeout", lambda: 1.0)

        def slow_check(path: Path, _git_dir: Path, **_kw: Any) -> str | None:
            time.sleep(1.2)
            probe = wrh.run_git(path, "rev-parse", "HEAD")
            return None if probe.returncode == 0 else "it could not be read"

        monkeypatch.setattr(wrh, "unique_commit_reason", slow_check)
        started = time.monotonic()
        with caplog.at_level("WARNING"):
            result = WorktreeRemoveHandler().handle({"cwd": str(repo), "worktree_path": str(wt)})
        assert result.to_json(EventType.WORKTREE_REMOVE.value) == {}
        assert time.monotonic() - started < Timeout.EVENT_HANDLER_BUDGET[EventType.WORKTREE_REMOVE]
        assert wt.exists()
        assert "it could not be read" in caplog.text

    def test_a_worktree_with_nothing_unique_is_still_removed(self, repo: Path) -> None:
        wt = _add_worktree(repo, "agent-nothing-unique")
        WorktreeRemoveHandler().handle({"cwd": str(repo), "worktree_path": str(wt)})
        assert not wt.exists()
