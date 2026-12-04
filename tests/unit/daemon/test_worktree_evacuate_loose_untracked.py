"""Ignored notes outside ``untracked/scratch/`` are archived with the scratch (N851).

A merged worktree that holds a brief or a capture at the top level of its
``untracked/`` was kept forever: the evacuation only knew ``untracked/scratch/``.
The branch is proven merged before the evacuation runs, so these plain files are
archived into the same store, each with a restore line, and the worktree goes.
Ignored content that is not a plain top-level file stays a blocker. Every test
runs on a real repository, a real linked worktree, the real archive store and
GNU tar.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from tests.support.scratch_tree import build_git_project, git

from claude_code_hooks_daemon.core.branch_cleanup import (
    scratch_only,
    worktree_blockers,
)
from claude_code_hooks_daemon.daemon.cli import build_parser
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.daemon.worktree_evacuate import (
    EvacuateSeams,
    Evacuation,
    evacuate_scratch,
)
from claude_code_hooks_daemon.utils.regenerable_paths import is_loose_untracked_file

_DAY = 86400.0
_NAME = "loose-notes"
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
    project = build_git_project(tmp_path).project
    (project / ".claude" / "hooks-daemon").mkdir(parents=True, exist_ok=True)
    git(project, "worktree", "add", "-q", "-b", _NAME, str(project / _RELATIVE))
    return project


@dataclass(frozen=True)
class _Target:
    name: str
    path: Path


def _worktree(main: Path) -> Path:
    return main / _RELATIVE


def _old(path: Path, content: bytes, now: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (now - 5 * _DAY, now - 5 * _DAY))


def _evacuate(main: Path, now: float, *, reap: bool = True) -> Evacuation:
    return evacuate_scratch(
        main,
        _Target(_NAME, _worktree(main)),
        reap=reap,
        seams=EvacuateSeams(
            confirm=lambda _relative, _gate: True,
            wall_clock=lambda: now,
            process_cwds=lambda: {1: Path("/elsewhere")},
        ),
    )


def _restore(main: Path, archive_id: str) -> int:
    args = build_parser().parse_args(
        ["scratch-sweep", "--root", "untracked", "restore", archive_id]
    )
    args.project_root = main
    code = args.func(
        args,
        wall_clock=time.time,
        process_cwds=lambda: {1: Path("/elsewhere")},
        confirm_apply=lambda _root, _notice: True,
    )
    assert isinstance(code, int)
    return code


def _ids(result: Evacuation) -> list[str]:
    return [
        line.split(" archive ", 1)[1].split(";", 1)[0]
        for line in result.lines
        if line.startswith("ARCHIVED")
    ]


class TestWhichEntriesAreLoose:
    @pytest.mark.parametrize(
        "entry", ["untracked/brief-1.md", "untracked/qa.txt", "untracked/g2.out"]
    )
    def test_a_plain_top_level_name_is_loose(self, entry: str) -> None:
        assert is_loose_untracked_file(entry) is True

    @pytest.mark.parametrize(
        "entry",
        [
            "untracked/venv/",
            "untracked/scratch/",
            "untracked/scratch/a.txt",
            "untracked/sub/a.txt",
            "untracked/.hidden",
            ".venv/",
            "build/out.txt",
            "untracked/-rf",
            "untracked/",
        ],
    )
    def test_everything_else_is_not(self, entry: str) -> None:
        assert is_loose_untracked_file(entry) is False


class TestVerdict:
    def test_loose_notes_beside_scratch_are_still_evacuable(self, main: Path) -> None:
        _old(_worktree(main) / "untracked" / "brief.md", b"brief", time.time())
        _old(_worktree(main) / "untracked" / "scratch" / "a.txt", b"a", time.time())
        assert scratch_only(_worktree(main), ()) is True

    def test_loose_notes_alone_are_evacuable(self, main: Path) -> None:
        _old(_worktree(main) / "untracked" / "brief.md", b"brief", time.time())
        assert worktree_blockers(_worktree(main), ()) == ("untracked/brief.md",)
        assert scratch_only(_worktree(main), ()) is True

    def test_ignored_content_outside_untracked_still_refuses(self, main: Path) -> None:
        _old(_worktree(main) / "untracked" / "brief.md", b"brief", time.time())
        _old(_worktree(main) / "build" / "out.bin", b"x", time.time())
        exclude = main / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("build/\n")
        assert "build/" in worktree_blockers(_worktree(main), ())
        assert scratch_only(_worktree(main), ()) is False

    def test_an_ignored_directory_under_untracked_still_refuses(self, main: Path) -> None:
        _old(_worktree(main) / "untracked" / "brief.md", b"brief", time.time())
        _old(_worktree(main) / "untracked" / "keep-dir" / "a.txt", b"a", time.time())
        assert scratch_only(_worktree(main), ()) is False


class TestEvacuation:
    def test_loose_notes_are_archived_with_a_restore_line_and_come_back(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        _old(_worktree(main) / "untracked" / "brief.md", b"brief", now)
        _old(_worktree(main) / "untracked" / "qa.txt", b"qa", now)

        result = _evacuate(main, now)

        assert result.evacuated, result.lines
        ids = _ids(result)
        assert len(ids) == 2
        text = "\n".join(result.lines)
        assert "untracked/brief.md" in text
        assert "scratch-sweep --root untracked restore" in text
        assert not (_worktree(main) / "untracked" / "brief.md").exists()
        assert not (_worktree(main) / "untracked" / "qa.txt").exists()
        assert worktree_blockers(_worktree(main), ()) == ()

        for archive_id in ids:
            assert _restore(main, archive_id) == 0
        assert (main / "untracked" / "brief.md").read_bytes() in {b"brief", b"qa"}
        assert {p.name for p in (main / "untracked").iterdir()} >= {"brief.md", "qa.txt"}

    def test_loose_notes_and_scratch_are_both_archived(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        _old(_worktree(main) / "untracked" / "brief.md", b"brief", now)
        _old(_worktree(main) / "untracked" / "scratch" / "a.txt", b"a", now)

        result = _evacuate(main, now)

        assert result.evacuated, result.lines
        assert len(_ids(result)) == 2
        assert worktree_blockers(_worktree(main), ()) == ()

    def test_the_dry_run_offers_and_changes_nothing(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        _old(_worktree(main) / "untracked" / "brief.md", b"brief", now)

        result = _evacuate(main, now, reap=False)

        assert result.offered
        assert not result.evacuated
        assert "untracked/brief.md" in "\n".join(result.lines)
        assert (_worktree(main) / "untracked" / "brief.md").read_bytes() == b"brief"

    def test_a_restore_never_overwrites_a_file_of_the_main_checkout(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        _old(_worktree(main) / "untracked" / "brief.md", b"theirs", now)
        _old(main / "untracked" / "brief.md", b"mine", now)

        result = _evacuate(main, now)

        assert result.evacuated, result.lines
        (archive_id,) = _ids(result)
        assert _restore(main, archive_id) == 1
        assert (main / "untracked" / "brief.md").read_bytes() == b"mine"

    def test_a_background_command_naming_a_note_keeps_it(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        _old(_worktree(main) / "untracked" / "brief.md", b"brief", now)
        record = get_untracked_dir(main) / "background-processes.jsonl"
        record.parent.mkdir(parents=True, exist_ok=True)
        line = {
            "command": f"tail -f {_worktree(main) / 'untracked' / 'brief.md'}",
            "recorded_at": time.time(),
            "pid": os.getpid(),
        }
        record.write_text(json.dumps(line) + "\n", encoding="utf-8")

        result = _evacuate(main, now)

        assert not result.evacuated
        assert (_worktree(main) / "untracked" / "brief.md").read_bytes() == b"brief"
        assert _ids(result) == []
