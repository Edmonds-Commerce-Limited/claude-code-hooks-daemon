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
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from tests.support.scratch_tree import build_git_project, commit_file, git

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core.agent_ownership import RunningHolds
from claude_code_hooks_daemon.core.branch_cleanup import (
    CleanupReport,
    clean_sweep,
    render,
    worktree_blockers,
)
from claude_code_hooks_daemon.core.scratch_verdict import KEEP_MARKER
from claude_code_hooks_daemon.daemon import worktree_evacuate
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


_ELSEWHERE: Mapping[int, Path] = {1: Path("/elsewhere")}


def _sweep(
    main: Path,
    *,
    dry_run: bool = False,
    process_cwds: Mapping[int, Path] | Callable[[], Mapping[int, Path]] = _ELSEWHERE,
    evacuate: bool = True,
    after_step: Callable[[str, str], None] | None = None,
) -> CleanupReport:
    read_cwds = process_cwds if callable(process_cwds) else (lambda: dict(process_cwds))
    evacuator = (
        sweep_evacuator(
            main,
            # A ctime cannot be set back, so the clock runs one TTL past it.
            seams=EvacuateSeams(
                wall_clock=lambda: time.time() + _DAY + 1,
                process_cwds=lambda: dict(_ELSEWHERE),
                after_step=after_step,
            ),
            process_cwds=read_cwds,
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
        self, main: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _old_scratch(main)
        built: list[Path] = []
        real = worktree_evacuate.sweep_evacuator

        def with_test_clock(
            checkout: Path, **_kw: object
        ) -> Callable[[str, Path, bool], tuple[bool, tuple[str, ...]]]:
            built.append(checkout)
            return real(
                checkout,
                seams=EvacuateSeams(
                    wall_clock=lambda: time.time() + _DAY + 1,
                    process_cwds=lambda: dict(_ELSEWHERE),
                ),
                process_cwds=lambda: dict(_ELSEWHERE),
            )

        monkeypatch.setattr(worktree_evacuate, "sweep_evacuator", with_test_clock)
        args = argparse.Namespace(
            clean=True, remote=False, apply=False, dry_run=False, json=False, all=False
        )

        assert _branch_sweep_clean(args, main, BranchesConfig()) == 0

        assert "would archive the scratch" in capsys.readouterr().out
        assert built == [main]
        assert _worktree(main).is_dir()


class TestStillRefused:
    def test_ignored_content_outside_untracked_keeps_it_and_touches_no_scratch(
        self, main: Path
    ) -> None:
        _old_scratch(main)
        exclude = main / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("notes/\n")
        (_worktree(main) / "notes").mkdir()
        (_worktree(main) / "notes" / "pr-body.md").write_text("agent notes\n")

        report = _sweep(main)

        assert _worktree(main).is_dir()
        assert (_worktree(main) / "untracked" / "scratch" / "old" / "a.txt").is_file()
        assert not (main / "untracked" / "scratch-archive").exists()
        assert any("notes/" in line for line in report.skipped)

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


#: Daemon runtime that lives in ``<project>/untracked/`` only in self-install mode;
#: a client's daemon keeps it under ``.claude/hooks-daemon/untracked/``.
_SELF_INSTALL_RUNTIME = [
    "untracked/.daemon-down-stops.log",
    "untracked/.daemon-down-stops.sess-1.Stop",
    "untracked/.daemon-down-stops.sess-1.SubagentStop.agent-1",
    "untracked/.exec-bit-checked",
    "untracked/.protected-paths.snapshot",
    "untracked/bin/hooks-relay",
    "untracked/cleanup_status.json",
    "untracked/daemon.launch.lock",
    "untracked/relay-build/hooks-relay-x86_64",
    "untracked/relay-repair/state.json",
]

#: Reports the daemon writes into ``<project>/untracked/`` in either mode.
_EVERY_MODE_RUNTIME = [
    "untracked/config-changes/v1.0.0-to-v1.1.0",
    "untracked/truth-changes/v1.0.0-to-v1.1.0",
]


def _make_self_install(main: Path) -> None:
    """Commit the daemon source marker on the branch, so the worktree is a self-install."""
    commit_file(_worktree(main), "src/claude_code_hooks_daemon/__init__.py", "", "marker")
    git(main, "merge", "-q", "--ff-only", _NAME)


def _write_runtime(main: Path, relative: str) -> None:
    target = _worktree(main) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("runtime\n")


class TestRuntimeFilesAreRegenerable:
    @pytest.mark.parametrize("relative", _SELF_INSTALL_RUNTIME + _EVERY_MODE_RUNTIME)
    def test_in_self_install_a_daemon_runtime_file_does_not_block(
        self, main: Path, relative: str
    ) -> None:
        _make_self_install(main)
        _write_runtime(main, relative)

        assert worktree_blockers(_worktree(main), DEFAULT_REGENERABLE_STORES) == ()

    @pytest.mark.parametrize("relative", _EVERY_MODE_RUNTIME)
    def test_in_a_client_the_daemon_reports_do_not_block(self, main: Path, relative: str) -> None:
        _write_runtime(main, relative)

        assert worktree_blockers(_worktree(main), DEFAULT_REGENERABLE_STORES) == ()

    @pytest.mark.parametrize("relative", _SELF_INSTALL_RUNTIME)
    def test_in_a_client_the_projects_own_same_named_file_still_blocks(
        self, main: Path, relative: str
    ) -> None:
        _write_runtime(main, relative)

        top = "/".join(relative.split("/")[:2])
        blockers = worktree_blockers(_worktree(main), DEFAULT_REGENERABLE_STORES)
        assert any(blocker.rstrip("/") == top for blocker in blockers), blockers

    def test_a_worktree_of_only_runtime_files_is_removed(self, main: Path) -> None:
        _make_self_install(main)
        for relative in ("untracked/cleanup_status.json", "untracked/config-changes/x"):
            target = _worktree(main) / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("runtime\n")

        report = _sweep(main)

        assert not _worktree(main).exists(), render(report)
        assert _NAME in report.deleted


_SESSION = "s-20261121T000000Z-abcdefgh"


def _kept_intact(main: Path) -> None:
    """The worktree, its branch and its scratch are all still there."""
    assert _worktree(main).is_dir()
    assert _NAME in _heads(main)


class TestEveryGuardHolds:
    def test_the_dry_run_lets_a_session_directory_through_and_changes_nothing(
        self, main: Path
    ) -> None:
        _old_scratch(main)
        session = _worktree(main) / "untracked" / "scratch" / _SESSION
        session.mkdir()
        (session / "child.txt").write_text("session work\n")

        report = _sweep(main, dry_run=True)

        text = "\n".join(render(report))
        assert not any(_SESSION in line for line in report.skipped), text
        _kept_intact(main)
        assert (session / "child.txt").is_file()
        assert not (main / "untracked" / "scratch-archive").exists()

    def test_a_session_directory_is_archived_and_the_worktree_removed(self, main: Path) -> None:
        _old_scratch(main)
        session = _worktree(main) / "untracked" / "scratch" / _SESSION
        session.mkdir()
        (session / "child.txt").write_text("session work\n")

        report = _sweep(main)

        assert not _worktree(main).exists(), render(report)
        assert _NAME in report.deleted
        assert (main / "untracked" / "scratch" / _SESSION).is_dir()
        assert (main / "untracked" / "scratch-archive").is_dir()

    def test_a_keep_marker_on_the_session_directory_keeps_the_worktree(self, main: Path) -> None:
        _old_scratch(main)
        session = _worktree(main) / "untracked" / "scratch" / _SESSION
        session.mkdir()
        (session / "child.txt").write_text("session work\n")
        (session / KEEP_MARKER).write_text("keep\n")

        report = _sweep(main)

        _kept_intact(main)
        assert (session / "child.txt").is_file()
        assert (_worktree(main) / "untracked" / "scratch" / "old" / "a.txt").is_file()
        assert not (main / "untracked" / "scratch-archive").exists()
        assert any(_SESSION in line for line in report.skipped), render(report)

    def test_unreadable_liveness_refuses(self, main: Path) -> None:
        _old_scratch(main)

        report = _sweep(main, process_cwds={})

        _kept_intact(main)
        assert not (main / "untracked" / "scratch-archive").exists()
        assert any("liveness unknown" in line for line in report.skipped), render(report)

    def test_a_process_arriving_before_the_pack_refuses(self, main: Path) -> None:
        _old_scratch(main)
        calls: list[int] = []

        def cwds() -> Mapping[int, Path]:
            calls.append(1)
            return dict(_ELSEWHERE) if len(calls) == 1 else {4242: _worktree(main).resolve()}

        report = _sweep(main, process_cwds=cwds)

        _kept_intact(main)
        assert (_worktree(main) / "untracked" / "scratch" / "old" / "a.txt").is_file()
        assert any("4242" in line for line in report.skipped), render(report)

    def test_a_file_appearing_during_the_archive_keeps_the_worktree(self, main: Path) -> None:
        _old_scratch(main)
        note = _worktree(main) / "untracked" / "pr-body.md"

        def write_note(step: str, _name: str) -> None:
            if step == "append":
                note.write_text("written while the archive ran\n")

        report = _sweep(main, after_step=write_note)

        _kept_intact(main)
        assert note.read_text() == "written while the archive ran\n"
        assert any("untracked/pr-body.md" in line for line in report.skipped), render(report)

    def test_an_archive_failing_part_way_keeps_the_worktree(self, main: Path) -> None:
        _old_scratch(main)
        second = _worktree(main) / "untracked" / "scratch" / "older"
        second.mkdir()
        (second / "b.txt").write_bytes(b"beta")
        past = time.time() - 5 * _DAY
        os.utime(second / "b.txt", (past, past))
        os.utime(second, (past, past))
        claims: list[str] = []

        def fail_second_claim(step: str, name: str) -> None:
            if step == "claim":
                claims.append(name)
                if len(claims) == 2:
                    raise OSError("disk full")

        report = _sweep(main, after_step=fail_second_claim)

        _kept_intact(main)
        assert any("evacuation refused" in line for line in report.skipped), render(report)

    def test_an_agent_hold_taken_after_the_plan_refuses(
        self, main: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _old_scratch(main)
        real = branch_cleanup.running_holds
        reads: list[int] = []

        def holds(untracked: Path, repo: Path) -> RunningHolds:
            reads.append(1)
            found = real(untracked, repo)
            if len(reads) == 1:
                return found
            return RunningHolds(branches=found.branches | {_NAME}, worktrees=found.worktrees)

        monkeypatch.setattr(branch_cleanup, "running_holds", holds)

        report = _sweep(main)

        _kept_intact(main)
        assert (_worktree(main) / "untracked" / "scratch" / "old" / "a.txt").is_file()
        assert not (main / "untracked" / "scratch-archive").exists()
        assert len(reads) >= 2, render(report)
