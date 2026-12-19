"""A proven-merged worktree's regenerable output and expired scratch are disposable (Plan 00665 O10).

Real git repositories with a bare origin: a main checkout with a linked worktree holding
scratch, a virtual environment, and (in the refusal tests) files that are neither.
"""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, ScratchConfig
from claude_code_hooks_daemon.core import merged_worktree_disposal as disposal
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, worktree_remove_argv
from claude_code_hooks_daemon.utils.git_repo import run_git as real_run_git

#: Two days on: the scratch these fixtures build is past the 24h scratch TTL at this time.
_TWO_DAYS = 48 * 3600
#: The one file the ``worktree`` fixture leaves: expired scratch, the only output that goes.
#: A log file, which the scratch sweep proves holds no value, so the entry is DISPOSABLE.
_SCRATCH_FILE = Path("untracked/scratch/s-x/entry/a.log")


def merged_leftovers_disposable(worktree: Path, blockers: tuple[str, ...], **kwargs: Any) -> bool:
    """The real check, judged two days from now with the default scratch config."""
    kwargs.setdefault("scratch", ScratchConfig())
    kwargs.setdefault("now", time.time() + _TWO_DAYS)
    return disposal.merged_leftovers_disposable(worktree, blockers, **kwargs)


def dispose_leftovers(worktree: Path, **kwargs: Any) -> disposal.Disposal:
    """The real disposal, two days from now, with the default scratch config and a proven merge."""
    kwargs.setdefault("scratch", ScratchConfig())
    kwargs.setdefault("prove_merged", lambda _worktree: None)
    kwargs.setdefault("now", time.time() + _TWO_DAYS)
    return disposal.dispose_leftovers(worktree, **kwargs)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _git_out(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text("untracked/\n.venv/\n.claude/reports/\ncommit-msg.txt\n")
    (main / "tracked.txt").write_text("t")
    _git(main, "add", ".")
    _git(main, "commit", "-q", "-m", "init")
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(main, "remote", "add", "origin", str(origin))
    _git(main, "push", "-q", "origin", "main")
    _git(main, "fetch", "-q", "origin")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(wt))
    (wt / "untracked" / "scratch" / "s-x" / "entry").mkdir(parents=True)
    (wt / "untracked" / "scratch" / "s-x" / "entry" / "a.log").write_text("in ttl")
    return wt


def _blockers(wt: Path) -> tuple[str, ...]:
    return ("untracked/scratch/",)


class TestDisposable:
    def test_leftovers_only_is_disposable(self, worktree: Path) -> None:
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is True

    def test_an_untracked_source_file_is_not(self, worktree: Path) -> None:
        (worktree / "new_module.py").write_text("work = 1\n")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False

    def test_a_modified_tracked_file_is_not(self, worktree: Path) -> None:
        (worktree / "tracked.txt").write_text("changed")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False

    def test_a_keep_marker_inside_is_not(self, worktree: Path) -> None:
        keep = worktree / "untracked" / "scratch" / "s-x" / "entry" / ".scratch-keep"
        keep.write_text("keep")
        assert merged_leftovers_disposable(worktree, _blockers(worktree)) is False

    def test_a_git_check_failure_blocker_is_not(self, worktree: Path) -> None:
        assert merged_leftovers_disposable(worktree, ("<git status failed: x>",)) is False


class TestDispose:
    def test_deletes_every_leftover_and_writes_one_event(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        events = tmp_path / "events.jsonl"
        result = dispose_leftovers(
            worktree, events_path=events, process_cwds=lambda: {1: Path("/elsewhere")}
        )
        assert result.deleted is True
        assert not (worktree / "untracked").exists()
        assert (worktree / "tracked.txt").exists()
        lines = [json.loads(line) for line in events.read_text().splitlines()]
        assert len(lines) == 1
        assert lines[0]["event"] == "worktree-leftovers-delete"
        assert lines[0]["path"] == str(worktree)
        assert lines[0]["files"] == 1
        assert lines[0]["reason"] == "merged-worktree"
        assert not (tmp_path / "scratch-archive").exists()

    def test_a_note_written_after_the_verdict_survives(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        late_entry = worktree / "untracked" / "scratch" / "s-x" / "entry" / "late-note.txt"
        late_session = worktree / "untracked" / "scratch" / "s-y" / "note.txt"

        def prove(_worktree: Path) -> None:
            late_entry.write_text("written during the merge proof")
            late_session.parent.mkdir()
            late_session.write_text("also written during it")

        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "events.jsonl",
            prove_merged=prove,
            process_cwds=lambda: {1: Path("/elsewhere")},
        )
        assert result.deleted is False
        assert late_entry.read_text() == "written during the merge proof"
        assert late_session.read_text() == "also written during it"
        assert not (worktree / _SCRATCH_FILE).exists()

    def test_a_file_changed_after_the_verdict_is_kept(self, worktree: Path, tmp_path: Path) -> None:
        listed = worktree / _SCRATCH_FILE

        def prove(_worktree: Path) -> None:
            listed.write_text("rewritten during the merge proof")

        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "events.jsonl",
            prove_merged=prove,
            process_cwds=lambda: {1: Path("/elsewhere")},
        )
        assert result.deleted is False
        assert listed.read_text() == "rewritten during the merge proof"

    def test_a_symlink_in_scratch_keeps_the_worktree(self, worktree: Path, tmp_path: Path) -> None:
        target = tmp_path / "outside.txt"
        target.write_text("x")
        link = worktree / "untracked" / "scratch" / "s-x" / "entry" / "link"
        link.symlink_to(target)
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "events.jsonl",
            process_cwds=lambda: {1: Path("/elsewhere")},
        )
        assert result.deleted is False
        assert link.is_symlink()
        assert (worktree / _SCRATCH_FILE).exists()

    def test_a_live_process_inside_refuses(self, worktree: Path, tmp_path: Path) -> None:
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {7: worktree / "untracked"},
        )
        assert result.deleted is False
        assert "live process" in result.lines[0]
        assert (worktree / "untracked").exists()

    def test_unreadable_liveness_refuses(self, worktree: Path, tmp_path: Path) -> None:
        result = dispose_leftovers(worktree, events_path=tmp_path / "e.jsonl", process_cwds=dict)
        assert result.deleted is False
        assert (worktree / "untracked").exists()

    def test_a_locked_worktree_refuses(self, worktree: Path, tmp_path: Path) -> None:
        _git(worktree, "worktree", "lock", str(worktree))
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert "locked" in result.lines[0]
        assert (worktree / "untracked").exists()

    def test_a_keep_marker_refuses(self, worktree: Path, tmp_path: Path) -> None:
        (worktree / "untracked" / "scratch" / "s-x" / ".scratch-keep").write_text("keep")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert "scratch-keep" in result.lines[0]
        assert (worktree / "untracked").exists()

    def test_an_untracked_source_file_is_never_deleted(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        source = worktree / "new_module.py"
        source.write_text("work = 1\n")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert source.read_text() == "work = 1\n"
        assert (worktree / "untracked").exists()

    def test_tracked_changes_refuse(self, worktree: Path, tmp_path: Path) -> None:
        (worktree / "tracked.txt").write_text("changed")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert (worktree / "untracked").exists()


def _marked_worktree(tmp_path: Path, tracked: str, marker: str, kept: str) -> Path:
    """A worktree where git lists an ignored keep marker and its kept file one by one.

    A tracked file beside them stops `ls-files --directory` from folding them into one
    directory entry (review of #642 at f29e5097b4).
    """
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / ".gitignore").write_text(".scratch-keep\nkeep-me.md\n")
    (main / tracked).parent.mkdir(parents=True, exist_ok=True)
    (main / tracked).write_text("tracked")
    _git(main, "add", ".")
    _git(main, "commit", "-q", "-m", "init")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(wt))
    (wt / marker).write_text("keep")
    (wt / kept).parent.mkdir(parents=True, exist_ok=True)
    (wt / kept).write_text("kept work")
    return wt


def _config() -> BranchesConfig:
    return BranchesConfig(integration_lines=["release/*"])


def _real_proof(wt: Path) -> Callable[[Path], str | None]:
    return disposal.default_merged_proof(_config(), "main")


def _commit_in(wt: Path, name: str) -> None:
    (wt / name).write_text(name)
    _git(wt, "add", name)
    _git(wt, "commit", "-q", "-m", name)


class TestOnlyKnownOutputGoes:
    def test_a_non_regenerable_ignored_file_keeps_the_worktree(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        report = worktree / ".claude" / "reports" / "r.md"
        report.parent.mkdir(parents=True)
        report.write_text("report")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert "neither disposable output nor scratch" in result.lines[0]
        assert report.read_text() == "report"
        assert (worktree / _SCRATCH_FILE).exists()

    def test_a_non_regenerable_untracked_ignored_out_file_is_not_disposable(
        self, worktree: Path
    ) -> None:
        (worktree / "untracked" / "out-1.txt").write_text("out")
        assert merged_leftovers_disposable(worktree, ("untracked/out-1.txt",)) is False

    def test_a_commit_message_file_keeps_the_worktree(self, worktree: Path, tmp_path: Path) -> None:
        (worktree / "commit-msg.txt").write_text("msg")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert (worktree / "commit-msg.txt").exists()

    def test_expired_scratch_is_still_removed(self, worktree: Path, tmp_path: Path) -> None:
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=_real_proof(worktree),
        )
        assert result.deleted is True
        assert not (worktree / "untracked" / "scratch").exists()

    @pytest.mark.parametrize("home", [".venv", "venv", "node_modules"])
    def test_an_environment_directory_goes_with_a_default_proven_worktree(
        self, worktree: Path, tmp_path: Path, home: str
    ) -> None:
        (worktree / home / "lib").mkdir(parents=True)
        (worktree / home / "lib" / "v.py").write_text("venv")
        exclude = Path(
            _git_out(worktree, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
        )
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(f"{home}/\n")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is True
        assert not (worktree / home).exists()


def _ignore(worktree: Path, *names: str) -> None:
    """Ignore each name at any depth through the repository's own exclude file."""
    common = Path(_git_out(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    exclude = common / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text("".join(f"{name}/\n" for name in names))


class TestRegenerableTopLevelDirectories:
    """Ruling 5: the listed top-level directories go, under every condition, else keep."""

    def _dispose(self, worktree: Path, tmp_path: Path, **kwargs: Any) -> disposal.Disposal:
        kwargs.setdefault("process_cwds", lambda: {1: Path("/x")})
        return dispose_leftovers(worktree, events_path=tmp_path / "e.jsonl", **kwargs)

    def test_venv_and_node_modules_are_removed_and_nothing_is_left(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        _ignore(worktree, "node_modules")
        (worktree / ".venv" / "lib").mkdir(parents=True)
        (worktree / ".venv" / "lib" / "v.py").write_text("v")
        (worktree / "node_modules" / "p").mkdir(parents=True)
        (worktree / "node_modules" / "p" / "i.js").write_text("x")
        result = self._dispose(worktree, tmp_path, prove_merged=_real_proof(worktree))
        assert result.deleted is True
        assert not (worktree / ".venv").exists()
        assert not (worktree / "node_modules").exists()
        assert not (worktree / "untracked").exists()

    def test_a_nested_repository_inside_a_venv_keeps_it(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        (worktree / ".venv" / "src" / "clone").mkdir(parents=True)
        _git(worktree / ".venv" / "src" / "clone", "init", "-q")
        result = self._dispose(worktree, tmp_path)
        assert result.deleted is False
        assert (worktree / ".venv" / "src" / "clone" / ".git").exists()
        assert (worktree / _SCRATCH_FILE).exists()

    def test_symlinks_inside_a_venv_are_unlinked_and_their_targets_untouched(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep")
        _ignore(worktree, ".venv")
        (worktree / ".venv" / "bin").mkdir(parents=True)
        (worktree / ".venv" / "lib64").symlink_to(outside)
        (worktree / ".venv" / "bin" / "python").symlink_to(outside / "keep.txt")
        (worktree / ".venv" / "dangling").symlink_to(tmp_path / "missing")
        result = self._dispose(worktree, tmp_path, prove_merged=_real_proof(worktree))
        assert result.deleted is True
        assert not (worktree / ".venv").exists()
        assert (outside / "keep.txt").read_text() == "keep"

    def test_a_symlink_to_a_directory_holding_a_git_is_unlinked_not_scanned(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        other = tmp_path / "other"
        other.mkdir()
        _git(other, "init", "-q")
        _ignore(worktree, "node_modules")
        (worktree / "node_modules").mkdir()
        (worktree / "node_modules" / "link").symlink_to(other)
        result = self._dispose(worktree, tmp_path, prove_merged=_real_proof(worktree))
        assert result.deleted is True
        assert not (worktree / "node_modules").exists()
        assert (other / ".git").exists()

    def test_a_listed_directory_that_is_itself_a_symlink_loses_only_the_link(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        target = tmp_path / "real-venv"
        (target / "lib").mkdir(parents=True)
        (target / "lib" / "v.py").write_text("v")
        common = Path(_git_out(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        (common / "info").mkdir(exist_ok=True)
        (common / "info" / "exclude").write_text(".venv\n")
        (worktree / ".venv").symlink_to(target)
        result = self._dispose(worktree, tmp_path, prove_merged=_real_proof(worktree))
        assert result.deleted is True
        assert not (worktree / ".venv").is_symlink()
        assert (target / "lib" / "v.py").read_text() == "v"

    def test_a_holder_proven_only_worktree_keeps_it(self, worktree: Path, tmp_path: Path) -> None:
        (worktree / ".venv").mkdir()
        (worktree / ".venv" / "v.py").write_text("v")
        result = self._dispose(worktree, tmp_path, prove_merged=lambda _wt: "not merged")
        assert result.deleted is False
        assert (worktree / ".venv" / "v.py").exists()
        assert (worktree / _SCRATCH_FILE).exists()

    def test_a_live_worktree_keeps_it(self, worktree: Path, tmp_path: Path) -> None:
        (worktree / ".venv").mkdir()
        (worktree / ".venv" / "v.py").write_text("v")
        result = self._dispose(worktree, tmp_path, process_cwds=lambda: {7: worktree})
        assert result.deleted is False
        assert (worktree / ".venv" / "v.py").exists()

    def test_an_unlisted_ignored_directory_keeps_the_worktree(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        _ignore(worktree, ".tox")
        (worktree / ".tox").mkdir()
        (worktree / ".tox" / "t").write_text("t")
        (worktree / ".venv").mkdir()
        (worktree / ".venv" / "v.py").write_text("v")
        result = self._dispose(worktree, tmp_path)
        assert result.deleted is False
        assert (worktree / ".tox" / "t").exists()
        assert (worktree / ".venv" / "v.py").exists()

    def test_a_listed_name_below_the_top_keeps_the_worktree(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        _ignore(worktree, "build")
        (worktree / "src" / "build").mkdir(parents=True)
        (worktree / "src" / "build" / "f").write_text("hand made")
        result = self._dispose(worktree, tmp_path)
        assert result.deleted is False
        assert (worktree / "src" / "build" / "f").exists()

    def test_a_directory_changed_after_the_scan_is_kept(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        (worktree / ".venv").mkdir()
        (worktree / ".venv" / "v.py").write_text("v")
        plans = disposal._regenerable_plans(worktree, (".venv/",))
        assert not isinstance(plans, str)
        (worktree / ".venv" / "late.txt").write_text("late")
        assert disposal._delete_regenerable(worktree, plans) == (0, 0, (".venv",))
        assert (worktree / ".venv" / "v.py").exists()

    def test_a_leftover_gained_after_the_gate_stops_the_delete(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        """The gate is read again at the delete: a new untracked path keeps every plan."""
        (worktree / ".venv").mkdir()
        (worktree / ".venv" / "v.py").write_text("v")
        plans = disposal._regenerable_plans(worktree, (".venv/",))
        assert not isinstance(plans, str)
        (worktree / "late-note.txt").write_text("late")
        assert disposal._delete_regenerable(worktree, plans) == (0, 0, (".venv",))
        assert (worktree / ".venv" / "v.py").exists()

    def test_a_nested_repository_appearing_after_the_gate_stops_the_delete(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        (worktree / ".venv").mkdir()
        (worktree / ".venv" / "v.py").write_text("v")
        plans = disposal._regenerable_plans(worktree, (".venv/",))
        assert not isinstance(plans, str)
        (worktree / ".venv" / ".git").mkdir()
        assert disposal._delete_regenerable(worktree, plans) == (0, 0, (".venv",))
        assert (worktree / ".venv" / "v.py").exists()

    def test_git_refusing_the_removal_keeps_the_worktree(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        """After the disposal, a plain ``git worktree remove`` refuses a locked worktree."""
        (worktree / ".venv").mkdir()
        (worktree / ".venv" / "v.py").write_text("v")
        common = _git_out(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir")
        main = Path(common).parent
        result = self._dispose(worktree, tmp_path, prove_merged=_real_proof(worktree))
        assert result.deleted is True
        _git(main, "worktree", "lock", str(worktree))
        refused = subprocess.run(
            ["git", *worktree_remove_argv(worktree)], cwd=main, capture_output=True, text=True
        )
        assert refused.returncode != 0
        assert worktree.exists()


class TestBuildOutputIsOnlyTheTopLevelOne:
    """``build/`` and ``dist/`` go at the top and keep the worktree nested."""

    @staticmethod
    def _ignore_everywhere(worktree: Path, name: str) -> None:
        """Ignore ``name/`` at any depth through the repository's own exclude file."""
        common = Path(_git_out(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        exclude = common / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(f"{name}/\n")

    @pytest.mark.parametrize("name", ["build", "dist"])
    def test_a_top_level_directory_goes(self, worktree: Path, tmp_path: Path, name: str) -> None:
        self._ignore_everywhere(worktree, name)
        (worktree / name).mkdir()
        (worktree / name / "out.bin").write_text("out")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is True
        assert not (worktree / name).exists()

    @pytest.mark.parametrize("name", ["build", "dist"])
    def test_a_nested_directory_keeps_the_worktree(
        self, worktree: Path, tmp_path: Path, name: str
    ) -> None:
        self._ignore_everywhere(worktree, name)
        nested = worktree / "src" / "x" / name
        nested.mkdir(parents=True)
        (nested / "file").write_text("hand made")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert (nested / "file").read_text() == "hand made"
        assert (worktree / _SCRATCH_FILE).exists()


class TestTheMergeIsProvedAtDisposal:
    def test_an_unmerged_tip_refuses(self, worktree: Path, tmp_path: Path) -> None:
        _commit_in(worktree, "new.txt")
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=_real_proof(worktree),
        )
        assert result.deleted is False
        assert "not merged" in result.lines[0]
        assert (worktree / _SCRATCH_FILE).exists()

    def test_a_plan_gone_stale_refuses(self, worktree: Path, tmp_path: Path) -> None:
        """Merged when planned; the remote default moved back before the deletion."""
        proof = _real_proof(worktree)
        assert proof(worktree) is None
        _commit_in(worktree, "late.txt")
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=proof,
        )
        assert result.deleted is False
        assert (worktree / _SCRATCH_FILE).exists()

    @staticmethod
    def _merge_into_line(worktree: Path, tmp_path: Path) -> Path:
        """Commit past main, then push that commit as the line ``release/x`` and fetch."""
        _commit_in(worktree, "line.txt")
        main = tmp_path / "main"
        _git(
            main,
            "push",
            "-q",
            "origin",
            f"{_git_out(worktree, 'rev-parse', 'HEAD')}:refs/heads/release/x",
        )
        _git(main, "fetch", "-q", "origin")
        return main

    def test_merged_into_a_pushed_declared_line_is_disposed(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        """A merge into a declared integration line finishes the work (owner ruling Q33)."""
        self._merge_into_line(worktree, tmp_path)
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=_real_proof(worktree),
        )
        assert result.deleted is True, result.lines
        assert not (worktree / _SCRATCH_FILE).exists()

    def test_merged_only_into_an_undeclared_line_refuses(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        self._merge_into_line(worktree, tmp_path)
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=disposal.default_merged_proof(BranchesConfig(), "main"),
        )
        assert result.deleted is False
        assert (worktree / _SCRATCH_FILE).exists()

    def test_a_line_whose_tracking_copy_is_stale_refuses(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        """The line was deleted on the remote after the last fetch: the copy proves nothing."""
        main = self._merge_into_line(worktree, tmp_path)
        _git(main, "push", "-q", "origin", ":refs/heads/release/x")
        _git(
            main,
            "update-ref",
            "refs/remotes/origin/release/x",
            _git_out(worktree, "rev-parse", "HEAD"),
        )
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=_real_proof(worktree),
        )
        assert result.deleted is False
        assert (worktree / _SCRATCH_FILE).exists()

    @staticmethod
    def _line_proof(ledgered: str | None) -> Callable[[Path], str | None]:
        """The real proof, with the active-wip ledger answering ``ledgered`` for every branch."""
        return disposal.default_merged_proof(
            _config(), "main", ledger_fn=lambda _worktree, _branch: ledgered
        )

    def test_a_just_cut_integration_line_in_the_ledger_is_kept(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        """#962: a line cut a moment ago has main's tip, so only the ledger shows it is live."""
        _git(worktree, "checkout", "-q", "-b", "release/x")
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=self._line_proof("release/x is in the active-wip ledger"),
        )
        assert result.deleted is False
        assert "integration line" in result.lines[0]
        assert "active-wip ledger" in result.lines[0]
        assert (worktree / _SCRATCH_FILE).exists()

    def test_a_released_integration_line_merged_into_the_default_is_disposed(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        """#962: a line merged into the default and out of the ledger is finished work."""
        _git(worktree, "checkout", "-q", "-b", "release/x")
        _commit_in(worktree, "line.txt")
        main = tmp_path / "main"
        _git(main, "push", "-q", "origin", f"{_git_out(worktree, 'rev-parse', 'HEAD')}:main")
        _git(main, "fetch", "-q", "origin")
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=self._line_proof(None),
        )
        assert result.deleted is True, result.lines
        assert not (worktree / _SCRATCH_FILE).exists()

    def test_an_integration_line_held_only_by_its_own_copy_is_kept(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        """#962: a line's own pushed copy proves nothing about the line; only the default does."""
        _git(worktree, "checkout", "-q", "-b", "release/x")
        self._merge_into_line(worktree, tmp_path)
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=self._line_proof(None),
        )
        assert result.deleted is False
        assert "not merged into refs/remotes/origin/main" in result.lines[0]
        assert (worktree / _SCRATCH_FILE).exists()

    def test_a_worktree_on_the_default_is_never_disposed(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        main = tmp_path / "main"
        _git(main, "checkout", "-q", "--detach")
        _git(worktree, "checkout", "-q", "main")
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=_real_proof(worktree),
        )
        assert result.deleted is False
        assert "default" in result.lines[0]
        assert (worktree / _SCRATCH_FILE).exists()


class TestADryRunGivesTheVerdictTheDeleteWould:
    """#962: the dry run reads every refusal the delete reads, the merge proof included."""

    def test_an_unproven_merge_is_refused_by_the_dry_run(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=lambda _worktree: "its HEAD is not merged",
            dry_run=True,
        )
        assert (result.deleted, result.offered) == (False, False)
        assert result.lines[0].startswith("KEEP")
        assert "not proven merged into the default: its HEAD is not merged" in result.lines[0]
        assert (worktree / _SCRATCH_FILE).exists()

    def test_a_proven_merge_is_offered_and_nothing_is_deleted(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            dry_run=True,
        )
        assert (result.deleted, result.offered) == (False, True)
        assert result.lines[0].startswith("OFFER")
        assert (worktree / _SCRATCH_FILE).exists()
        assert not (tmp_path / "e.jsonl").exists()

    def test_a_dry_run_and_a_delete_agree_on_a_refusal(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        (worktree / "stray.txt").write_text("not output")
        dry = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            dry_run=True,
        )
        real = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert dry.offered is False
        assert dry.lines == real.lines


def _scripted_git(replies: dict[str, int]) -> Callable[..., subprocess.CompletedProcess[str]]:
    """A git that answers each sub-command with its scripted exit status, a tip for rev-parse."""

    def run(_cwd: Path, *args: str, **_: object) -> subprocess.CompletedProcess[str]:
        code = replies.get(args[0], 0)
        out = "feature\n" if args[0] == "symbolic-ref" else "a" * 40 + "\n"
        return subprocess.CompletedProcess(["git", *args], code, out if code == 0 else "", "x")

    return run


class TestTheProofReadsGitHonestly:
    """Only exit 1 of ``symbolic-ref`` means detached; any other failure refuses."""

    def _proof(self, replies: dict[str, int]) -> Callable[[Path], str | None]:
        return disposal.default_merged_proof(
            _config(),
            "main",
            run_fn=_scripted_git(replies),
            live_fn=lambda _cwd, _remote: {"main": "a" * 40},
        )

    def test_a_detached_head_is_proven_by_ancestry(self) -> None:
        assert self._proof({"symbolic-ref": 1})(Path("/x")) is None

    @pytest.mark.parametrize("code", [128, GIT_TIMED_OUT, 2])
    def test_a_symbolic_ref_failure_other_than_detached_refuses(self, code: int) -> None:
        assert self._proof({"symbolic-ref": code})(Path("/x")) is not None

    @pytest.mark.parametrize("code", [128, GIT_TIMED_OUT])
    def test_a_rev_parse_failure_refuses(self, code: int) -> None:
        assert self._proof({"rev-parse": code})(Path("/x")) is not None

    @pytest.mark.parametrize("code", [128, GIT_TIMED_OUT])
    def test_a_merge_base_error_or_timeout_refuses(self, code: int) -> None:
        reason = self._proof({"merge-base": code})(Path("/x"))
        assert reason is not None
        assert "could not compare" in reason

    def test_an_unmerged_tip_refuses(self) -> None:
        reason = self._proof({"merge-base": 1})(Path("/x"))
        assert reason is not None
        assert "not merged" in reason


class TestAProofGitFailureRefusesTheDisposal:
    @pytest.mark.parametrize("failing", ["symbolic-ref", "rev-parse", "merge-base"])
    @pytest.mark.parametrize("code", [128, GIT_TIMED_OUT])
    def test_nothing_is_deleted(
        self, worktree: Path, tmp_path: Path, failing: str, code: int
    ) -> None:
        def flaky(cwd: Path, *args: str, **kw: Any) -> subprocess.CompletedProcess[str]:
            if args[0] == failing:
                return subprocess.CompletedProcess(["git", *args], code, "", "failed")
            return real_run_git(cwd, *args, **kw)

        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            prove_merged=disposal.default_merged_proof(_config(), "main", run_fn=flaky),
        )
        assert result.deleted is False
        assert "not proven merged" in result.lines[0]
        assert (worktree / _SCRATCH_FILE).exists()
        assert (worktree / "untracked" / "scratch").exists()


class TestTheProofIsTheLastThingBeforeTheDelete:
    def test_it_runs_after_every_read_of_the_tree(
        self, worktree: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []

        def recording_git(cwd: Path, *args: str, **kw: Any) -> subprocess.CompletedProcess[str]:
            calls.append(args[0])
            return real_run_git(cwd, *args, **kw)

        real_scratch = disposal._expired_scratch
        real_nested = disposal._nested_repository

        def scratch_walk(*args: Any, **kwargs: Any) -> Any:
            calls.append("scratch-walk")
            return real_scratch(*args, **kwargs)

        def nested_walk(*args: Any) -> str | None:
            calls.append("nested-walk")
            return real_nested(*args)

        monkeypatch.setattr(disposal, "_expired_scratch", scratch_walk)
        monkeypatch.setattr(disposal, "_nested_repository", nested_walk)

        def proof(_worktree: Path) -> str | None:
            calls.append("proof")
            return None

        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {1: Path("/x")},
            run_fn=recording_git,
            prove_merged=proof,
        )
        assert result.deleted is True
        assert calls.count("proof") == 1
        assert calls[-1] == "proof"
        assert {"status", "ls-files", "scratch-walk", "nested-walk"} <= set(calls[:-1])


class TestOnlyNarrowOutputGoesNotReports:
    """Reports and evidence a project may list as regenerable are never disposed of."""

    @pytest.mark.parametrize(
        "kept",
        [
            "untracked/logs/x",
            "untracked/config-changes/x",
            "untracked/truth-changes/x",
            "untracked/acceptance/x",
            "untracked/spend-ledger/x",
            "untracked/cache-sidecar/x",
        ],
    )
    def test_a_report_directory_keeps_the_worktree(
        self, worktree: Path, tmp_path: Path, kept: str
    ) -> None:
        report = worktree / kept
        report.parent.mkdir(parents=True)
        report.write_text("evidence")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is False
        assert kept in result.lines[0]
        assert report.read_text() == "evidence"
        assert (worktree / _SCRATCH_FILE).exists()

    def test_a_nested_cache_is_regenerable_output_like_the_top_level_dependencies(
        self, worktree: Path, tmp_path: Path
    ) -> None:
        (worktree / "node_modules" / "p").mkdir(parents=True)
        (worktree / "node_modules" / "p" / "i.js").write_text("x")
        (worktree / "pkg" / "__pycache__").mkdir(parents=True)
        (worktree / "pkg" / "__pycache__" / "m.pyc").write_text("x")
        exclude = Path(
            _git_out(worktree, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
        )
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("node_modules/\n__pycache__/\n")
        result = dispose_leftovers(
            worktree, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/x")}
        )
        assert result.deleted is True
        assert not (worktree / "node_modules").exists()
        assert not (worktree / "pkg" / "__pycache__").exists()


class TestALiveWorktreeIsKept:
    def test_a_process_inside_keeps_the_leftovers(self, worktree: Path, tmp_path: Path) -> None:
        result = dispose_leftovers(
            worktree,
            events_path=tmp_path / "e.jsonl",
            process_cwds=lambda: {9: worktree / "untracked" / "scratch"},
            prove_merged=_real_proof(worktree),
        )
        assert result.deleted is False
        assert "live process" in result.lines[0]
        assert (worktree / _SCRATCH_FILE).exists()


_MARKER_CASES = [
    pytest.param("notes/README.txt", "notes/.scratch-keep", "notes/keep-me.md", id="beside"),
    pytest.param(
        "notes/sub/README.txt", "notes/.scratch-keep", "notes/sub/keep-me.md", id="ancestor"
    ),
]


class TestAKeepMarkerGitListsAsAFile:
    @pytest.mark.parametrize(("tracked", "marker", "kept"), _MARKER_CASES)
    def test_is_not_disposable(self, tmp_path: Path, tracked: str, marker: str, kept: str) -> None:
        wt = _marked_worktree(tmp_path, tracked, marker, kept)
        assert merged_leftovers_disposable(wt, ("notes/",)) is False

    @pytest.mark.parametrize(("tracked", "marker", "kept"), _MARKER_CASES)
    def test_is_never_deleted(self, tmp_path: Path, tracked: str, marker: str, kept: str) -> None:
        wt = _marked_worktree(tmp_path, tracked, marker, kept)
        result = dispose_leftovers(
            wt, events_path=tmp_path / "e.jsonl", process_cwds=lambda: {1: Path("/elsewhere")}
        )
        assert result.deleted is False
        assert (wt / kept).read_text() == "kept work"
        assert (wt / marker).exists()
