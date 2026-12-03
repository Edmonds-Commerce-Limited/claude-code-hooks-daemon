"""`branch-sweep --clean --apply` archives a merged worktree's scratch, then removes it (Plan 00646 Task 2.3).

N774: a merged branch whose worktree held nothing but the daemon's own
``untracked/scratch/`` stayed in the merged pool for ever, because the only
route that archived scratch asked for a typed phrase at a terminal. The sweep
now archives that scratch into the main checkout's store through the same
evacuation the reap uses (restorable with ``scratch-sweep restore <id>``) and
then removes the worktree and deletes the branch. Anything else a removal
could lose still keeps the worktree, exactly as before.

N776: the daemon's own runtime files under ``untracked/`` are regenerable, so
they never keep a merged worktree alive.

Every test runs on a real repository, a real linked worktree, the real
classification, archive store and GNU tar.
"""

from __future__ import annotations

import argparse
import os
import time
from collections.abc import Mapping
from pathlib import Path

import pytest
from tests.support.scratch_tree import build_git_project, commit_file, git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import (
    CleanupReport,
    clean_sweep,
    render,
    worktree_blockers,
)
from claude_code_hooks_daemon.daemon.cli import _branch_sweep_clean, build_parser, cmd_scratch_sweep
from claude_code_hooks_daemon.daemon.worktree_evacuate import EvacuateSeams, sweep_evacuator
from claude_code_hooks_daemon.utils.regenerable_paths import DEFAULT_REGENERABLE_STORES

_DAY = 86400.0
_NAME = "merged-work"
_RELATIVE = f"untracked/worktrees/{_NAME}"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test Author")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test Author")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.com")
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def main(tmp_path: Path) -> Path:
    """A main checkout pushed to ``origin`` and a linked worktree whose branch is merged."""
    project = build_git_project(tmp_path).project
    (project / ".claude" / "hooks-daemon").mkdir(parents=True, exist_ok=True)
    worktree = project / _RELATIVE
    git(project, "worktree", "add", "-q", "-b", _NAME, str(worktree))
    commit_file(worktree, "src/feature.py", "print('feature')\n", "feature")
    git(project, "merge", "-q", "--ff-only", _NAME)
    git(project, "push", "-q", "origin", "main")
    git(project, "fetch", "-q", "origin")
    return project


def _worktree(main: Path) -> Path:
    return main / _RELATIVE


def _old_scratch(main: Path) -> Path:
    """One due entry in the worktree's scratch: ``old/a.txt``, five days idle."""
    entry = _worktree(main) / "untracked" / "scratch" / "old"
    entry.mkdir(parents=True)
    (entry / "a.txt").write_bytes(b"alpha")
    past = time.time() - 5 * _DAY
    os.utime(entry / "a.txt", (past, past))
    os.utime(entry, (past, past))
    return entry


def _sweep(
    main: Path,
    *,
    dry_run: bool = False,
    process_cwds: Mapping[int, Path] | None = None,
    evacuate: bool = True,
) -> CleanupReport:
    cwds = dict(process_cwds or {})
    evacuator = (
        sweep_evacuator(
            main,
            # A ctime cannot be set back, so the clock runs one TTL past it.
            seams=EvacuateSeams(
                wall_clock=lambda: time.time() + _DAY + 1,
                process_cwds=lambda: {1: Path("/elsewhere")},
            ),
            process_cwds=lambda: cwds,
        )
        if evacuate
        else None
    )
    return clean_sweep(
        main,
        BranchesConfig(),
        dry_run=dry_run,
        untracked=main / "untracked",
        evacuate=evacuator,
    )


def _heads(main: Path) -> set[str]:
    return set(git(main, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


def _restore_ids(lines: list[str]) -> list[str]:
    marker = "scratch-sweep restore "
    return [line.split(marker, 1)[1].split()[0].strip("`;,") for line in lines if marker in line]


class TestScratchOnlyWorktree:
    def test_scratch_is_archived_then_the_worktree_and_branch_go(self, main: Path) -> None:
        _old_scratch(main)

        report = _sweep(main)

        lines = render(report)
        assert not _worktree(main).exists(), lines
        assert _NAME not in _heads(main), lines
        assert _NAME in report.deleted
        ids = _restore_ids(lines)
        assert len(ids) == 1, lines
        main_scratch = main / "untracked" / "scratch"
        main_scratch.mkdir(parents=True, exist_ok=True)
        args = build_parser().parse_args(["scratch-sweep", "restore", ids[0]])
        args.project_root = main
        assert cmd_scratch_sweep(args) == 0
        assert (main_scratch / "old" / "a.txt").read_bytes() == b"alpha"

    def test_a_dry_run_says_it_would_archive_and_changes_nothing(self, main: Path) -> None:
        _old_scratch(main)

        report = _sweep(main, dry_run=True)

        text = "\n".join(render(report))
        assert "would archive the scratch" in text
        assert _worktree(main).is_dir()
        assert (_worktree(main) / "untracked" / "scratch" / "old" / "a.txt").is_file()
        assert not (main / "untracked" / "scratch-archive").exists()

    def test_without_an_evacuator_the_worktree_is_kept_as_before(self, main: Path) -> None:
        _old_scratch(main)

        report = _sweep(main, evacuate=False)

        assert _worktree(main).is_dir()
        assert any("untracked/scratch/" in line for line in report.skipped)

    def test_the_cli_dry_run_offers_the_archive(
        self, main: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _old_scratch(main)
        args = argparse.Namespace(
            clean=True, remote=False, apply=False, dry_run=False, json=False, all=False
        )

        assert _branch_sweep_clean(args, main, BranchesConfig()) == 0

        assert "would archive the scratch" in capsys.readouterr().out
        assert _worktree(main).is_dir()


class TestStillRefused:
    def test_a_note_outside_scratch_keeps_it_and_touches_no_scratch(self, main: Path) -> None:
        _old_scratch(main)
        (_worktree(main) / "untracked" / "pr-body.md").write_text("agent notes\n")

        report = _sweep(main)

        assert _worktree(main).is_dir()
        assert (_worktree(main) / "untracked" / "scratch" / "old" / "a.txt").is_file()
        assert not (main / "untracked" / "scratch-archive").exists()
        assert any("untracked/pr-body.md" in line for line in report.skipped)

    def test_a_stray_untracked_file_keeps_it(self, main: Path) -> None:
        _old_scratch(main)
        (_worktree(main) / "stray.txt").write_text("not ignored\n")

        report = _sweep(main)

        assert _worktree(main).is_dir()
        assert (_worktree(main) / "untracked" / "scratch" / "old" / "a.txt").is_file()
        assert not (main / "untracked" / "scratch-archive").exists()
        assert any("stray.txt" in line for line in report.skipped)

    def test_a_dirty_tracked_file_keeps_it(self, main: Path) -> None:
        _old_scratch(main)
        (_worktree(main) / "src" / "feature.py").write_text("print('edited')\n")

        report = _sweep(main)

        assert _worktree(main).is_dir()
        assert (_worktree(main) / "untracked" / "scratch" / "old" / "a.txt").is_file()
        assert not (main / "untracked" / "scratch-archive").exists()
        assert any("src/feature.py" in line for line in report.skipped)

    def test_a_live_process_in_the_worktree_keeps_it(self, main: Path) -> None:
        _old_scratch(main)

        report = _sweep(main, process_cwds={4242: _worktree(main).resolve()})

        assert _worktree(main).is_dir()
        assert _NAME in _heads(main)
        assert (_worktree(main) / "untracked" / "scratch" / "old" / "a.txt").is_file()
        assert not (main / "untracked" / "scratch-archive").exists()
        assert any("live process" in line and "4242" in line for line in report.skipped)


class TestRuntimeFilesAreRegenerable:
    @pytest.mark.parametrize(
        "relative",
        [
            "untracked/.protected-paths.snapshot",
            "untracked/bin/hooks-relay",
            "untracked/cleanup_status.json",
            "untracked/daemon.launch.lock",
            "untracked/relay-build/hooks-relay-x86_64",
            "untracked/relay-repair/state.json",
            "untracked/config-changes/v1.0.0-to-v1.1.0",
            "untracked/truth-changes/v1.0.0-to-v1.1.0",
        ],
    )
    def test_a_daemon_runtime_file_does_not_block(self, main: Path, relative: str) -> None:
        target = _worktree(main) / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("runtime\n")

        assert worktree_blockers(_worktree(main), DEFAULT_REGENERABLE_STORES) == ()

    def test_a_worktree_of_only_runtime_files_is_removed(self, main: Path) -> None:
        for relative in ("untracked/cleanup_status.json", "untracked/config-changes/x"):
            target = _worktree(main) / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("runtime\n")

        report = _sweep(main)

        assert not _worktree(main).exists(), render(report)
        assert _NAME in report.deleted
