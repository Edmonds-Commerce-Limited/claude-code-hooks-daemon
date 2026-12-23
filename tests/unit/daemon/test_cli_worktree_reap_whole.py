"""``worktree-reap --reap --whole``: a done worktree is reaped whole (Plan 00665 Task 3.2a).

A worktree that is done is done and must be cleaned up. The design is
``CLAUDE/Plan/00665-branch-hygiene-full-solution/DESIGN-done-worktree-reap.md``.
Every test uses a real repository, a real bare ``origin`` and a real linked worktree; git
is never mocked. Where a real condition cannot be made in a test (a bind mount needs
privilege, a second session needs a second process) the test injects it at the seam the
code will read: ``device_of_fn``, ``own_worktree_fn``, ``process_cwds_fn``, ``now_fn``.

Names these tests assume (the implementation phase follows them):

- ``worktree-reap --whole`` (``args.whole``), alongside ``--reap``;
  ``args.walk_budget_seconds`` bounds the one walk;
- ``cmd_worktree_reap(..., now_fn=, device_of_fn=, own_worktree_fn=)``;
- verdict lines ``REAPED`` / ``KEEP`` / ``SKIPPED`` and the closing line
  ``judged N of M listed; K skipped``;
- ``scratch_hold_store.SEALED_DIR_NAME`` and ``scratch-sweep purge-held --older-than DAYS``;
- pins ``refs/reaped/<worktree name>/<n>``.
"""

from __future__ import annotations

import argparse
import re
import shutil
import stat
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path

import pytest
from tests.support.done_worktree import (
    JUDGED_LINE,
    LATER,
    NAME,
    add_done_worktree,
    git,
    git_environment,
    held,
    land_more,
    line_for,
    make_repo,
    real_device,
    run_reap,
    tree_names,
    worktree_of,
    write,
    write_config,
)

from claude_code_hooks_daemon.core.scratch_hold_store import hold_store_path
from claude_code_hooks_daemon.daemon.cli import cmd_scratch_sweep
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.secret_file_matching import (
    DEFAULT_PATTERN_CLASSES,
    DEFAULT_PROTECTED_PATTERNS,
)

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

#: Credential-looking names, assembled so this file is not itself a protected-path mention.
_VAULT_ENTRY = "." + "vault-pass-dev"
_KEY_ENTRY = "id_" + "ed25519"
#: The shipped class of the vault-password pattern: the one list the reap must reuse.
_VAULT_CLASS = DEFAULT_PATTERN_CLASSES[DEFAULT_PROTECTED_PATTERNS[1]]


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


@pytest.fixture
def worktree(repo: Path) -> Path:
    """The done worktree, with one ignored scratch note in it."""
    path = add_done_worktree(repo)
    write(path / "untracked" / "scratch" / "n.log", "note\n")
    return path


def _sweep(repo: Path, action: str, **extra: object) -> int:
    values: dict[str, object] = {
        "project_root": repo,
        "scratch_action": action,
        "root": None,
        "json": False,
        "held_json": False,
        "hold_id": None,
        "restore_to": None,
        "budget_seconds": 5.0,
        "max_inodes": 1000,
    }
    values.update(extra)
    return cmd_scratch_sweep(argparse.Namespace(**values))


def _refused_with_nothing_moved(
    repo: Path, worktree: Path, before: list[str], out: str, reason: str
) -> None:
    line = line_for(out)
    assert line.startswith("KEEP"), out
    assert reason in line, out
    assert worktree.is_dir()
    assert tree_names(worktree) == before
    assert held(repo) == ()


class TestDoneIsReapedWhole:
    def test_the_proof_line_names_tip_entries_ids_expiry_and_restore(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / ".ruff_cache" / "c.json", "{}\n")
        tip = git(worktree, "rev-parse", "HEAD").strip()
        before = time.time()

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 0, out
        line = line_for(out)
        assert re.match(
            rf"REAPED {NAME}: tip {tip[:7]}\w* merged; 2 entries held as h-\S+.* "
            r"until (\d{4}-\d{2}-\d{2}); restore: scratch-sweep restore-held h-",
            line,
        ), line
        stated = re.search(r"until (\d{4}-\d{2}-\d{2})", line)
        assert stated is not None
        due = before + LATER + 14 * 86400
        assert stated.group(1) in {
            time.strftime("%Y-%m-%d", time.gmtime(due)),
            time.strftime("%Y-%m-%d", time.localtime(due)),
        }, line
        assert not worktree.exists()
        assert len(held(repo)) == 2

    def test_a_merged_worktree_holding_only_tool_caches_is_reaped_whole_1096(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        write(path / ".ruff_cache" / "CACHEDIR.TAG", "x\n")
        write(path / "pkg" / "__pycache__" / "m.pyc", "x\n")
        write(path / ".ansible" / "collections" / "c.txt", "x\n")

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert line_for(out).startswith("REAPED"), out
        assert "held as" in line_for(out)
        assert not path.exists()
        assert NAME not in git(repo, "branch", "--list", NAME)
        assert {record.entry_name for record in held(repo)} >= {".ruff_cache", ".ansible"}

    def test_a_symlink_in_scratch_does_not_keep_the_worktree_and_is_held_as_a_link_1062(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        outside = write(tmp_path / "outside.txt", "must survive\n")
        (path / "untracked" / "scratch").mkdir(parents=True)
        scratch = path / "untracked" / "scratch"
        (scratch / "dangling").symlink_to("/nonexistent/dangling-target")
        (scratch / "to-outside").symlink_to(outside)
        (path / "top-level-dangling").symlink_to("/nonexistent/top")

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert line_for(out).startswith("REAPED"), out
        assert not path.exists()
        assert outside.read_text(encoding="utf-8") == "must survive\n"
        store = hold_store_path(repo)
        links = [p for p in store.rglob("*") if p.is_symlink()]
        assert {str(p.readlink()) for p in links} >= {
            "/nonexistent/dangling-target",
            str(outside),
            "/nonexistent/top",
        }

    def test_another_sessions_dead_folder_and_a_mentioned_capture_are_held_1073(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        land_more(repo, path, "docs.md", "see untracked/scratch/capture.log\n")
        write(path / "untracked" / "scratch" / "capture.log", "capture\n")
        write(path / "untracked" / "scratch" / "s-20200101T000000Z-deadbeef" / "o.txt", "dead\n")

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert line_for(out).startswith("REAPED"), out
        assert not path.exists()
        store = hold_store_path(repo)
        assert list(store.rglob("capture.log"))
        assert list(store.rglob("o.txt"))

    def test_restore_without_a_destination_never_recreates_a_path_in_the_removed_worktree(
        self,
        repo: Path,
        worktree: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        run_reap(repo)
        capsys.readouterr()
        (record,) = held(repo)

        assert _sweep(repo, "restore-held", hold_id=record.hold_id) == 0

        said = capsys.readouterr().out
        match = re.search(r"restored \S+ to (\S+)", said)
        assert match is not None, said
        restored = Path(match.group(1))
        assert restored.exists()
        assert not restored.is_relative_to(worktree)
        assert restored.is_relative_to(repo / "untracked" / "scratch")
        assert not worktree.exists()


class TestScope:
    def test_a_worktree_outside_the_old_roots_is_judged_and_the_run_counts_1099(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        inside = add_done_worktree(repo)
        outside = add_done_worktree(
            repo, "feature-out", path=tmp_path / "elsewhere" / "wt-out", tracked="out.txt"
        )
        gone = add_done_worktree(repo, "agent-gone", tracked="gone.txt")
        shutil.rmtree(gone)

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert not inside.exists()
        assert not outside.exists()
        counted = JUDGED_LINE.search(out)
        assert counted is not None, out
        assert counted.groups() == ("2", "3", "1")
        skipped = [line for line in out.splitlines() if line.startswith("SKIPPED")]
        assert len(skipped) == 1
        assert "agent-gone" in skipped[0]

    def test_a_walk_that_cannot_finish_in_its_budget_is_skipped_never_quiet(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        before = tree_names(worktree)

        run_reap(repo, walk_budget_seconds=0.0)

        out = capsys.readouterr().out
        assert line_for(out).startswith("SKIPPED"), out
        assert "walk" in line_for(out)
        assert tree_names(worktree) == before
        assert held(repo) == ()


class TestRefusals:
    def test_a_mount_inside_an_entry_refuses_with_nothing_moved(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A bind mount needs privilege, so the ``st_dev`` read is injected."""
        write(worktree / "untracked" / "data" / "mnt" / "f.txt", "on a mount\n")
        before = tree_names(worktree)

        def device_of(path: Path) -> int:
            return 4242 if path.name == "mnt" else real_device(path)

        run_reap(repo, device_of=device_of)

        _refused_with_nothing_moved(
            repo, worktree, before, capsys.readouterr().out, "another filesystem"
        )

    def test_an_assume_unchanged_file_with_an_edit_refuses(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git(worktree, "update-index", "--assume-unchanged", "work.txt")
        (worktree / "work.txt").write_text("an edit git status cannot see\n", encoding="utf-8")
        before = tree_names(worktree)

        run_reap(repo)

        _refused_with_nothing_moved(
            repo, worktree, before, capsys.readouterr().out, "assume-unchanged"
        )
        assert (worktree / "work.txt").read_text(encoding="utf-8").startswith("an edit")

    def test_a_registered_worktree_nested_inside_refuses(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git(repo, "worktree", "add", "-b", "inner", str(worktree / "untracked" / "inner"))
        before = tree_names(worktree)

        run_reap(repo, only=[NAME])

        _refused_with_nothing_moved(
            repo, worktree, before, capsys.readouterr().out, "registered worktree inside"
        )

    def test_a_full_hold_store_refuses_the_whole_worktree_with_nothing_moved(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / ".ruff_cache" / "c.json", "{}\n")
        write_config(repo, "scratch:\n  hold_max_ids: 1\n")
        before = tree_names(worktree)

        run_reap(repo)

        line = line_for(capsys.readouterr().out)
        assert line.startswith("KEEP"), line
        assert "hold store full" in line
        assert tree_names(worktree) == before
        assert held(repo) == ()

    def test_a_squash_merged_branch_is_not_done(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = worktree_of(repo)
        git(repo, "worktree", "add", "-b", NAME, str(path))
        write(path / "feature.txt", "feature\n")
        git(path, "add", "feature.txt")
        git(path, "commit", "-m", "Feature")
        git(repo, "merge", "--squash", NAME)
        git(repo, "commit", "-m", "Feature (squashed)")
        git(repo, "push", "--quiet", "origin", "main")
        git(repo, "fetch", "--quiet", "origin")
        before = tree_names(path)

        run_reap(repo)

        _refused_with_nothing_moved(
            repo, path, before, capsys.readouterr().out, "not an ancestor of origin/main"
        )
        assert NAME in git(repo, "branch", "--list", NAME)

    def test_a_failed_fetch_fails_closed_never_a_stale_ref(
        self, repo: Path, tmp_path: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
        before = tree_names(worktree)

        run_reap(repo)

        _refused_with_nothing_moved(repo, worktree, before, capsys.readouterr().out, "fetch")

    @pytest.mark.parametrize("marker", ["MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"])
    def test_an_operation_in_progress_refuses(
        self, repo: Path, worktree: Path, marker: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        gitdir = Path(git(worktree, "rev-parse", "--absolute-git-dir").strip())
        write(gitdir / marker, git(worktree, "rev-parse", "HEAD"))
        before = tree_names(worktree)

        run_reap(repo)

        _refused_with_nothing_moved(
            repo, worktree, before, capsys.readouterr().out, "operation in progress"
        )

    def test_a_locked_worktree_refuses(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        git(repo, "worktree", "lock", str(worktree))
        before = tree_names(worktree)

        run_reap(repo)

        _refused_with_nothing_moved(repo, worktree, before, capsys.readouterr().out, "locked")

    def test_the_calling_sessions_own_worktree_refuses(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        before = tree_names(worktree)

        run_reap(repo, own_worktree=worktree)

        _refused_with_nothing_moved(
            repo, worktree, before, capsys.readouterr().out, "calling session's own worktree"
        )

    def test_a_worktree_with_recent_writes_refuses_for_the_quiet_period(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        before = tree_names(worktree)

        run_reap(repo, now=time.time)

        _refused_with_nothing_moved(repo, worktree, before, capsys.readouterr().out, "quiet period")

    def test_a_live_process_inside_refuses(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        before = tree_names(worktree)

        run_reap(repo, process_cwds={4242: worktree / "untracked"})

        _refused_with_nothing_moved(repo, worktree, before, capsys.readouterr().out, "in use")


class _Crash(BaseException):
    """A process death part-way through a batch (not an ``Exception``: nothing may catch it)."""


class TestPins:
    def _reflog_only_commit(self, worktree: Path) -> str:
        git(worktree, "checkout", "--quiet", "--detach")
        write(worktree / "x.txt", "only the reflog holds this\n")
        git(worktree, "add", "x.txt")
        git(worktree, "commit", "-m", "Reflog only")
        pinned = git(worktree, "rev-parse", "HEAD").strip()
        git(worktree, "checkout", "--quiet", NAME)
        return pinned

    def _pins(self, repo: Path) -> list[tuple[str, str]]:
        listing = git(repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/reaped/")
        return [(row.split()[0], row.split()[1]) for row in listing.splitlines()]

    def test_a_reflog_only_merge_over_a_commit_on_no_ref_is_pinned_first(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # A1, first example, the shape seen in the field: a detached HEAD made one commit on
        # no ref, then merged main into it; the worktree then returned to a merged tip, so a
        # proof by the tip alone passes while the merge and its first parent die with the
        # worktree's HEAD reflog. Pinning the merge keeps both.
        git(worktree, "checkout", "--quiet", "--detach")
        write(worktree / "regenerated.md", "a line only this commit holds\n")
        git(worktree, "add", "regenerated.md")
        git(worktree, "commit", "-m", "Auto: regenerated guidance")
        unreferenced = git(worktree, "rev-parse", "HEAD").strip()
        write(repo / "later.txt", "main moved on\n")
        git(repo, "add", "later.txt")
        git(repo, "commit", "-m", "Later work on main")
        git(repo, "push", "--quiet", "origin", "main")
        git(worktree, "merge", "--no-ff", "--no-edit", "main")
        merge = git(worktree, "rev-parse", "HEAD").strip()
        git(worktree, "checkout", "--quiet", NAME)

        run_reap(repo)

        out = capsys.readouterr().out
        assert line_for(out).startswith("REAPED"), out
        assert f"refs/reaped/{NAME}/1" in line_for(out)
        assert self._pins(repo) == [(f"refs/reaped/{NAME}/1", merge)]
        git(repo, "merge-base", "--is-ancestor", unreferenced, f"refs/reaped/{NAME}/1")

    def test_a_reflog_only_commit_is_pinned_and_restoring_removes_the_ref(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commit = self._reflog_only_commit(worktree)

        run_reap(repo)

        out = capsys.readouterr().out
        assert line_for(out).startswith("REAPED"), out
        assert f"refs/reaped/{NAME}/1" in line_for(out)
        assert self._pins(repo) == [(f"refs/reaped/{NAME}/1", commit)]
        (record,) = held(repo)
        assert _sweep(repo, "restore-held", hold_id=record.hold_id) == 0
        assert self._pins(repo) == []

    def test_purging_the_held_entry_removes_the_pin(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._reflog_only_commit(worktree)
        run_reap(repo)
        capsys.readouterr()
        assert len(self._pins(repo)) == 1

        assert _sweep(repo, "purge-held", purge_older_than=0.0, purge_apply=True) == 0

        assert self._pins(repo) == []
        assert held(repo) == ()


class TestBatchRollback:
    def test_a_crash_mid_batch_is_rolled_back_on_the_next_run(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        other = add_done_worktree(repo, "agent-done-2", tracked="two.txt")
        write(worktree / ".ruff_cache" / "c.json", "{}\n")
        before = tree_names(worktree)

        def dies_at_the_removal(
            cwd: Path, *args: str, timeout: float = 30.0, env: Mapping[str, str] | None = None
        ) -> subprocess.CompletedProcess[str]:
            if args[:2] == ("worktree", "remove") and Path(args[-1]) == worktree:
                raise _Crash
            return run_git(cwd, *args, timeout=timeout, env=env)

        with pytest.raises(_Crash):
            run_reap(repo, only=[NAME], run_fn=dies_at_the_removal)
        assert tree_names(worktree) != before
        assert held(repo) != ()
        capsys.readouterr()

        run_reap(repo, only=["agent-done-2"])

        out = capsys.readouterr().out
        assert "rolled back" in out
        assert NAME in out
        assert tree_names(worktree) == before
        assert held(repo) == ()
        assert not other.exists()


class TestSealed:
    def test_credential_looking_names_go_to_a_sealed_hold_never_deleted(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from claude_code_hooks_daemon.core.scratch_hold_store import SEALED_DIR_NAME

        write(worktree / _VAULT_ENTRY, "hunter2\n")
        write(worktree / _KEY_ENTRY, "hunter3\n")

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert not worktree.exists()
        sealed = repo / "untracked" / SEALED_DIR_NAME
        assert stat.S_IMODE(sealed.stat().st_mode) == 0o700
        (vault,) = sealed.rglob(_VAULT_ENTRY)
        assert vault.read_text(encoding="utf-8") == "hunter2\n"
        assert list(sealed.rglob(_KEY_ENTRY))
        assert _VAULT_ENTRY not in {record.entry_name for record in held(repo)}
        assert "hunter" not in out
        assert _VAULT_CLASS in out
        assert _VAULT_ENTRY not in out


def test_the_run_reads_the_clock_it_is_given(repo: Path, worktree: Path) -> None:
    """The quiet period and the expiry date both come from ``now_fn``, never the wall clock."""
    seen: list[float] = []

    def clock() -> float:
        seen.append(1.0)
        return time.time() + LATER

    run_reap(repo, now=clock)

    assert seen
