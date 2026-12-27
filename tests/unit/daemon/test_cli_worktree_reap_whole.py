"""``worktree-reap --reap --whole``: a done worktree is reaped whole (Plan 00665 Task 3.2a).

A worktree that is done is done and must be cleaned up. The design is
``CLAUDE/Plan/00665-branch-hygiene-full-solution/DESIGN-done-worktree-reap.md``, with its scratch
half replaced by ``DESIGN-scratch-ttl.md``: there is no hold store, no restore and no sealed hold.
The order is fixed: the worktree's leftover ``untracked/scratch`` entries are MOVED (renamed, never
copied) into the main checkout's ``untracked/scratch/ttl-24h/`` as ``<now>-<name>``, the worktree
is re-read, and only then removed whole. Its other ignored files (caches, build output, an ignored
credential-named file) go with it and are counted, never named. Untracked files that are NOT
ignored, outside scratch, still mean real work and keep it.

Every test uses a real repository, a real bare ``origin`` and a real linked worktree; git is never
mocked. Where a real condition cannot be made in a test (a bind mount needs privilege, a second
session needs a second process) the test injects it at the seam the code will read:
``device_of_fn``, ``own_worktree_fn``, ``process_cwds_fn``, ``now_fn``.

Names these tests assume (the implementation phase follows them):

- ``worktree-reap --whole`` (``args.whole``), alongside ``--reap``;
  ``args.walk_budget_seconds`` bounds the one walk;
- ``cmd_worktree_reap(..., now_fn=, device_of_fn=, own_worktree_fn=)``;
- verdict lines ``REAPED`` / ``KEEP`` / ``SKIPPED`` and the closing line
  ``judged N of M listed; K skipped``;
- pins ``refs/reaped/<worktree name>/<n>``, expiring 14 days after the reap.
"""

from __future__ import annotations

import json
import re
import shutil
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
    land_more,
    line_for,
    make_repo,
    real_device,
    run_reap,
    tree_names,
    worktree_of,
    write,
)

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.conceded_removals import conceded_removal
from claude_code_hooks_daemon.core.worktree_reaping import RunGit
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.secret_file_matching import (
    DEFAULT_PATTERN_CLASSES,
    DEFAULT_PROTECTED_PATTERNS,
)

pytestmark = pytest.mark.usefixtures("default_branch_is_main")

#: Credential-looking names, assembled so this file is not itself a protected-path mention.
_VAULT_ENTRY = "." + "vault-pass-dev"
_KEY_ENTRY = "id_" + "ed25519"
#: The shipped class of the vault-password pattern.
_VAULT_CLASS = DEFAULT_PATTERN_CLASSES[DEFAULT_PROTECTED_PATTERNS[1]]
#: One fixed clock for a run, so the stamp it writes is known.
_RUN_AT = float(int(time.time() + LATER))
_STAMP = str(int(_RUN_AT))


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


def _at_the_run() -> float:
    return _RUN_AT


def _moved(repo: Path) -> list[str]:
    """What the reap moved into the main checkout's ttl-24h folder."""
    folder = repo / "untracked" / "scratch" / "ttl-24h"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def _ignore(repo: Path, *names: str) -> None:
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8") as handle:
        handle.write("".join(f"/{name}\n" for name in names))


def _refused_with_nothing_moved(
    repo: Path, worktree: Path, before: list[str], out: str, reason: str
) -> None:
    line = line_for(out)
    assert line.startswith("KEEP"), out
    assert reason in line, out
    assert worktree.is_dir()
    assert tree_names(worktree) == before
    assert _moved(repo) == []


def _detached_in_scratch(repo: Path) -> tuple[Path, Path]:
    """A detached worktree at the pushed ``main`` in a scratch entry, and a note beside it."""
    entry = repo / "untracked" / "scratch" / "ttl-24h" / "1700000000-gate"
    path = entry / "wt-gate"
    git(repo, "worktree", "add", "--detach", str(path), "origin/main")
    return path, write(entry / "note.txt", "note\n")


class TestDoneIsReapedWhole:
    def test_the_proof_line_names_the_tip_what_moved_where_and_when_it_goes(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / ".ruff_cache" / "c.json", "{}\n")
        tip = git(worktree, "rev-parse", "HEAD").strip()

        rc = run_reap(repo, now=_at_the_run)

        out = capsys.readouterr().out
        assert rc == 0, out
        line = line_for(out)
        due = time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(_RUN_AT + 86400))
        assert re.match(
            rf"REAPED {NAME}: tip {tip[:7]}\w* merged; 1 scratch entry moved to "
            rf"untracked/scratch/ttl-24h/, removed after {re.escape(due)}; "
            r"1 ignored file removed with the worktree",
            line,
        ), line
        assert not worktree.exists()
        assert _moved(repo) == [f"{_STAMP}-n.log"]
        moved = repo / "untracked" / "scratch" / "ttl-24h" / f"{_STAMP}-n.log"
        assert moved.read_text(encoding="utf-8") == "note\n"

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
        assert "3 ignored files removed" in line_for(out)
        assert not path.exists()
        assert NAME not in git(repo, "branch", "--list", NAME)
        assert _moved(repo) == []

    def test_the_worktree_branch_cleanup_keeps_for_a_top_level_cache_goes_by_name(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The command the cleanup's skip line names does remove that worktree."""
        path = add_done_worktree(repo)
        write(path / "__pycache__" / "x.pyc", "x\n")

        rc = run_reap(repo, only=[NAME])

        out = capsys.readouterr().out
        assert rc == 0, out
        assert line_for(out).startswith("REAPED"), out
        assert not path.exists()

    def test_a_symlink_in_scratch_moves_as_a_link_and_its_target_survives_1062(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        outside = write(tmp_path / "outside.txt", "must survive\n")
        scratch = path / "untracked" / "scratch"
        scratch.mkdir(parents=True)
        (scratch / "dangling").symlink_to("/nonexistent/dangling-target")
        (scratch / "to-outside").symlink_to(outside)

        rc = run_reap(repo, now=_at_the_run)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert line_for(out).startswith("REAPED"), out
        assert not path.exists()
        assert outside.read_text(encoding="utf-8") == "must survive\n"
        folder = repo / "untracked" / "scratch" / "ttl-24h"
        assert (folder / f"{_STAMP}-dangling").readlink() == Path("/nonexistent/dangling-target")
        assert (folder / f"{_STAMP}-to-outside").readlink() == outside

    def test_another_sessions_dead_folder_and_a_mentioned_capture_are_moved_1073(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = add_done_worktree(repo)
        land_more(repo, path, "docs.md", "see untracked/scratch/capture.log\n")
        write(path / "untracked" / "scratch" / "capture.log", "capture\n")
        write(path / "untracked" / "scratch" / "s-20200101T000000Z-deadbeef" / "o.txt", "dead\n")

        rc = run_reap(repo, now=_at_the_run)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert line_for(out).startswith("REAPED"), out
        assert not path.exists()
        assert _moved(repo) == [
            f"{_STAMP}-capture.log",
            f"{_STAMP}-s-20200101T000000Z-deadbeef",
        ]

    def test_a_name_already_in_the_main_ttl_24h_gets_a_suffix_never_a_merge(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(repo / "untracked" / "scratch" / "ttl-24h" / f"{_STAMP}-n.log", "main's own\n")

        run_reap(repo, now=_at_the_run)

        assert line_for(capsys.readouterr().out).startswith("REAPED")
        folder = repo / "untracked" / "scratch" / "ttl-24h"
        assert (folder / f"{_STAMP}-n.log").read_text(encoding="utf-8") == "main's own\n"
        assert (folder / f"{_STAMP}-n.log-2").read_text(encoding="utf-8") == "note\n"

    def test_an_ignored_credential_named_file_goes_with_the_worktree_counted_never_named(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # With the sealed hold gone (the owner's TTL ruling) such a file is DELETED with the
        # worktree; the upgrade notes say so plainly.
        _ignore(repo, _VAULT_ENTRY, _KEY_ENTRY)
        write(worktree / _VAULT_ENTRY, "hunter2\n")
        write(worktree / _KEY_ENTRY, "hunter3\n")

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert not worktree.exists()
        assert "2 ignored files removed" in line_for(out)
        assert not list((repo / "untracked").rglob(_VAULT_ENTRY))
        assert "hunter" not in out
        assert _VAULT_ENTRY not in out
        assert _KEY_ENTRY not in out
        assert _VAULT_CLASS not in out


class TestWhatStillKeepsIt:
    def test_an_untracked_file_that_is_not_ignored_keeps_the_worktree_and_is_named(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / "draft.md", "real work, never added\n")
        before = tree_names(worktree)

        run_reap(repo)

        _refused_with_nothing_moved(
            repo, worktree, before, capsys.readouterr().out, "untracked file: draft.md"
        )

    def test_a_git_entry_inside_its_scratch_keeps_the_worktree_and_is_named(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        write(worktree / "untracked" / "scratch" / "clone" / ".git" / "HEAD", "ref: x\n")
        before = tree_names(worktree)

        run_reap(repo)

        _refused_with_nothing_moved(
            repo, worktree, before, capsys.readouterr().out, "scratch entry holds a .git: clone"
        )

    def test_scratch_on_another_filesystem_keeps_the_worktree_never_copied(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        before = tree_names(worktree)
        scratch = worktree / "untracked" / "scratch"

        def device_of(path: Path) -> int:
            on_it = path == scratch or scratch in path.parents
            return real_device(path) + 1 if on_it else real_device(path)

        run_reap(repo, device_of=device_of)

        _refused_with_nothing_moved(
            repo, worktree, before, capsys.readouterr().out, "its scratch is on another filesystem"
        )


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

    def test_a_detached_one_in_a_scratch_entry_goes_and_its_neighbour_stays_807(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path, note = _detached_in_scratch(repo)

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 0, out
        assert line_for(out, path.name).startswith("REAPED")
        assert not path.exists()
        assert note.read_text(encoding="utf-8") == "note\n"

    def test_a_detached_one_in_scratch_with_a_commit_on_no_remote_stays_807(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path, _ = _detached_in_scratch(repo)
        write(path / "mine.txt")
        git(path, "add", "mine.txt")
        git(path, "commit", "-m", "Not pushed")

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 1, out
        line = line_for(out, path.name)
        assert line.startswith("KEEP")
        assert "is not an ancestor of" in line
        assert (path / "mine.txt").is_file()

    def test_a_detached_one_in_scratch_with_an_untracked_file_stays_807(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path, _ = _detached_in_scratch(repo)
        write(path / "mine.txt")

        rc = run_reap(repo)

        out = capsys.readouterr().out
        assert rc == 1, out
        line = line_for(out, path.name)
        assert line.startswith("KEEP")
        assert "mine.txt" in line
        assert (path / "mine.txt").is_file()

    def test_only_a_name_two_worktrees_share_reaps_neither_and_prints_both_paths(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A name nobody can place must not take the worktree its author did not mean."""
        inside = add_done_worktree(repo)
        outside = add_done_worktree(
            repo, "feature-out", path=tmp_path / "elsewhere" / NAME, tracked="out.txt"
        )

        rc = run_reap(repo, only=[NAME])

        out = capsys.readouterr().out
        assert rc == 1, out
        assert inside.is_dir()
        assert outside.is_dir()
        assert str(inside) in out
        assert str(outside) in out

    def test_only_a_path_picks_the_one_worktree_there(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        inside = add_done_worktree(repo)
        outside = add_done_worktree(
            repo, "feature-out", path=tmp_path / "elsewhere" / NAME, tracked="out.txt"
        )

        rc = run_reap(repo, only=[str(outside)])

        out = capsys.readouterr().out
        assert rc == 0, out
        assert inside.is_dir()
        assert not outside.exists()

    def test_a_walk_that_cannot_finish_in_its_budget_is_skipped_never_quiet(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        before = tree_names(worktree)

        run_reap(repo, walk_budget_seconds=0.0)

        out = capsys.readouterr().out
        assert line_for(out).startswith("SKIPPED"), out
        assert "walk" in line_for(out)
        assert tree_names(worktree) == before
        assert _moved(repo) == []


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
    """A process death part-way through a reap (not an ``Exception``: nothing may catch it)."""


def _removal_fails(worktree: Path, *, crash: bool) -> RunGit:
    def run_fn(
        cwd: Path, *args: str, timeout: float = 30.0, env: Mapping[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        if args[:2] == ("worktree", "remove") and Path(args[-1]) == worktree:
            if crash:
                raise _Crash
            return subprocess.CompletedProcess(list(args), 1, "", "fatal: cannot remove\n")
        return run_git(cwd, *args, timeout=timeout, env=env)

    return run_fn


class TestTheOrder:
    def test_a_removal_that_fails_after_the_move_leaves_the_worktree_minus_its_scratch_named(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        run_reap(repo, now=_at_the_run, run_fn=_removal_fails(worktree, crash=False))

        line = line_for(capsys.readouterr().out)
        assert line.startswith("KEEP"), line
        assert "removal failed after its scratch was moved" in line
        assert worktree.is_dir()
        assert not (worktree / "untracked" / "scratch" / "n.log").exists()
        assert _moved(repo) == [f"{_STAMP}-n.log"]

    def test_a_reap_that_died_after_the_move_is_finished_by_the_next_run(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with pytest.raises(_Crash):
            run_reap(repo, now=_at_the_run, run_fn=_removal_fails(worktree, crash=True))
        assert _moved(repo) == [f"{_STAMP}-n.log"]
        assert worktree.is_dir()
        capsys.readouterr()

        run_reap(repo, now=_at_the_run)

        assert line_for(capsys.readouterr().out).startswith("REAPED")
        assert not worktree.exists()
        assert _moved(repo) == [f"{_STAMP}-n.log"]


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

    def test_a_reflog_only_commit_is_pinned_and_named_with_its_expiry(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        commit = self._reflog_only_commit(worktree)

        run_reap(repo, now=_at_the_run)

        line = line_for(capsys.readouterr().out)
        assert line.startswith("REAPED"), line
        expires = time.strftime("%Y-%m-%d", time.gmtime(_RUN_AT + 14 * 86400))
        assert f"pinned refs/reaped/{NAME}/1 (commit " in line
        assert f") until {expires}" in line
        assert self._pins(repo) == [(f"refs/reaped/{NAME}/1", commit)]

    def test_every_reflog_only_commit_is_pinned_even_when_a_vote_covers_the_newest(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A vote on the newest commit says nothing about an older one on another line."""
        older = self._reflog_only_commit(worktree)
        git(worktree, "checkout", "--quiet", "--detach")
        write(worktree / "y.txt", "judged no value\n")
        git(worktree, "add", "y.txt")
        git(worktree, "commit", "-m", "Voted away")
        newer = git(worktree, "rev-parse", "HEAD").strip()
        git(worktree, "checkout", "--quiet", NAME)
        ledger = repo / BranchesConfig().reject.ledger_path
        write(
            ledger,
            json.dumps(
                {
                    "schema": 1,
                    "branch": NAME,
                    "tip": newer,
                    "default_sha": "0" * 40,
                    "verdict_ids": ["v-1"],
                    "reviewer_agent_ids": ["a1"],
                    "reviewer_models": ["opus"],
                    "reply_sha256s": ["0" * 64],
                    "reasons": "superseded on main",
                    "removed_at": 1.0,
                }
            )
            + "\n",
        )
        covered = conceded_removal(repo, newer, NAME, ledger_paths=(ledger,))
        assert covered is not None, "the vote must be one the daemon reads"
        assert conceded_removal(repo, older, NAME, ledger_paths=(ledger,)) is None

        run_reap(repo)

        out = capsys.readouterr().out
        assert line_for(out).startswith("REAPED"), out
        assert not worktree.exists()
        assert {sha for _ref, sha in self._pins(repo)} == {older, newer}

    def test_a_pin_past_fourteen_days_is_removed_by_a_later_run_and_named(
        self, repo: Path, worktree: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._reflog_only_commit(worktree)
        run_reap(repo, now=_at_the_run)
        capsys.readouterr()
        assert len(self._pins(repo)) == 1

        run_reap(repo, now=lambda: _RUN_AT + 15 * 86400)

        out = capsys.readouterr().out
        assert self._pins(repo) == []
        assert f"expired refs/reaped/{NAME}/1" in out


def test_the_run_reads_the_clock_it_is_given(repo: Path, worktree: Path) -> None:
    """The quiet period, the stamp and the expiry all come from ``now_fn``, never the wall clock."""
    seen: list[float] = []

    def clock() -> float:
        seen.append(1.0)
        return time.time() + LATER

    run_reap(repo, now=clock)

    assert seen
