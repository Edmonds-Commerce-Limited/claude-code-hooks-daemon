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
from typing import Any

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
from claude_code_hooks_daemon.utils.regenerable_paths import (
    is_loose_untracked_dir,
    is_loose_untracked_file,
)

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

    def test_an_ignored_directory_under_untracked_is_evacuable(self, main: Path) -> None:
        _old(_worktree(main) / "untracked" / "brief.md", b"brief", time.time())
        _old(_worktree(main) / "untracked" / "keep-dir" / "a.txt", b"a", time.time())
        assert scratch_only(_worktree(main), ()) is True

    def test_a_directory_below_a_directory_is_not_a_loose_name(self, main: Path) -> None:
        assert is_loose_untracked_dir("untracked/sub/deep/") is False
        assert is_loose_untracked_dir("untracked/scratch/") is False
        assert is_loose_untracked_dir("untracked/probe/") is True
        assert is_loose_untracked_dir("untracked/probe") is False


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

    def test_n860_a_note_a_tracked_file_cites_is_archived_never_expiring(self, main: Path) -> None:
        """A tracked journal cites ``untracked/qa.txt``: the cited file is archived, not refused.

        The scratch path archives a REFERENCED entry under a never-expiring hold; a loose
        entry gets the same rule, so a cited capture no longer keeps the worktree.
        """
        now = time.time() + 3 * _DAY
        worktree = _worktree(main)
        (worktree / "journal.md").write_text("tailed untracked/qa.txt\n", encoding="utf-8")
        git(worktree, "add", "journal.md")
        git(worktree, "commit", "-q", "-m", "cite a capture")
        _old(worktree / "untracked" / "qa.txt", b"qa", now)
        _old(worktree / "untracked" / "other.txt", b"other", now)

        result = _evacuate(main, now)

        assert result.evacuated, result.lines
        ids = _ids(result)
        assert len(ids) == 2
        assert not (worktree / "untracked" / "qa.txt").exists()
        records = (main / "untracked" / "scratch-archive" / "index.jsonl").read_text()
        parsed = [json.loads(line) for line in records.splitlines()]
        by_path = {record["original_path"]: record for record in parsed}
        assert by_path["untracked/qa.txt"]["verdict"] == "REFERENCED"
        assert by_path["untracked/qa.txt"]["expires_at"] is None
        assert by_path["untracked/other.txt"]["expires_at"] is not None
        for archive_id in ids:
            assert _restore(main, archive_id) == 0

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


class TestLooseDirectories:
    def test_a_directory_is_archived_restorable_and_the_worktree_goes(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        _old(_worktree(main) / "untracked" / "probe" / "a.txt", b"a", now)
        _old(_worktree(main) / "untracked" / "probe" / "sub" / "b.txt", b"b", now)

        result = _evacuate(main, now)

        assert result.evacuated, result.lines
        (archive_id,) = _ids(result)
        assert "untracked/probe" in "\n".join(result.lines)
        assert not (_worktree(main) / "untracked" / "probe").exists()
        assert worktree_blockers(_worktree(main), ()) == ()
        assert _restore(main, archive_id) == 0
        assert (main / "untracked" / "probe" / "sub" / "b.txt").read_bytes() == b"b"

    def test_a_symlinked_directory_is_held(self, main: Path, tmp_path: Path) -> None:
        now = time.time() + 3 * _DAY
        target = tmp_path / "elsewhere"
        target.mkdir()
        (target / "x.txt").write_text("x")
        (_worktree(main) / "untracked").mkdir(parents=True, exist_ok=True)
        (_worktree(main) / "untracked" / "linked").symlink_to(target, target_is_directory=True)

        result = _evacuate(main, now)

        assert not result.evacuated
        assert _ids(result) == []
        assert (_worktree(main) / "untracked" / "linked").is_symlink()
        assert (target / "x.txt").exists()

    def test_a_regenerable_directory_is_neither_archived_nor_a_blocker(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        _old(_worktree(main) / "untracked" / "venv-x" / "lib.py", b"v", now)
        _old(_worktree(main) / "untracked" / "brief.md", b"brief", now)
        regenerable = ("untracked/venv-*/",)
        assert worktree_blockers(_worktree(main), regenerable) == ("untracked/brief.md",)
        assert scratch_only(_worktree(main), regenerable) is True

    def test_an_unlisted_venv_like_directory_is_not_special_cased(self, main: Path) -> None:
        # Not regenerable by the configured list: judged like any other ignored directory.
        assert is_loose_untracked_dir("untracked/venv-x/") is True

    def test_an_oversize_directory_is_refused_naming_its_size(
        self, main: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import claude_code_hooks_daemon.daemon.worktree_evacuate as module

        now = time.time() + 3 * _DAY
        for index in range(6):
            _old(_worktree(main) / "untracked" / "big" / f"f{index}.txt", b"data", now)
        original = module._walk_directories
        monkeypatch.setattr(
            module,
            "_walk_directories",
            lambda root, names, _cap, when: original(root, names, 3, when),
        )

        result = _evacuate(main, now)

        assert not result.evacuated
        text = "\n".join(result.lines)
        assert "untracked/big: too large to archive (inode cap of 3 reached)" in text
        assert (_worktree(main) / "untracked" / "big" / "f0.txt").exists()

    def test_a_git_repository_with_an_unpushed_commit_is_held(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        clone = _worktree(main) / "untracked" / "myclone"
        clone.mkdir(parents=True)
        git(clone, "init", "-q")
        _old(clone / "work.txt", b"unpushed work", now)
        git(clone, "add", "work.txt")
        git(clone, "commit", "-q", "-m", "unpushed")

        result = _evacuate(main, now)

        assert not result.evacuated
        assert _ids(result) == []
        text = "\n".join(result.lines)
        assert "untracked/myclone: held, STUCK: " in text
        assert (
            "myclone/.git is a repository unrelated to the project; "
            "move it aside or archive it by hand"
        ) in text
        assert (clone / "work.txt").exists()
        assert _worktree(main).exists()

    def test_a_directory_with_a_keep_marker_is_held(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        pinned = _worktree(main) / "untracked" / "pinned"
        _old(pinned / "a.txt", b"a", now)
        _old(pinned / ".scratch-keep", b"keep this please", now)

        result = _evacuate(main, now)

        assert not result.evacuated
        assert _ids(result) == []
        assert "untracked/pinned: held, KEPT" in "\n".join(result.lines)
        assert (pinned / "a.txt").exists()

    def test_a_keep_marker_dropped_after_judging_is_held_not_archived(
        self, main: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import claude_code_hooks_daemon.daemon.worktree_evacuate as module

        now = time.time() + 3 * _DAY
        late = _worktree(main) / "untracked" / "late-pin"
        _old(late / "a.txt", b"a", now)
        original = module._judge_directories

        def judge_then_pin(*args: Any) -> Any:
            judged = original(*args)
            (late / ".scratch-keep").write_text("pinned just now")
            return judged

        monkeypatch.setattr(module, "_judge_directories", judge_then_pin)

        result = _evacuate(main, now)

        assert not result.evacuated
        assert _ids(result) == []
        assert "untracked/late-pin: held, KEPT" in "\n".join(result.lines)
        assert (late / "a.txt").exists()
        assert _worktree(main).exists()

    def test_a_directory_with_a_hard_linked_file_is_archived_by_content(
        self, main: Path, tmp_path: Path
    ) -> None:
        """N872: a name outside the entry keeps the bytes, so the link no longer holds it."""
        now = time.time() + 3 * _DAY
        outside = tmp_path / "outside.txt"
        outside.write_text("shared")
        linked = _worktree(main) / "untracked" / "linked-dir"
        linked.mkdir(parents=True)
        os.link(outside, linked / "shared.txt")

        result = _evacuate(main, now)

        assert result.evacuated, result.lines
        (archive_id,) = _ids(result)
        assert not linked.exists()
        assert outside.read_text() == "shared"
        assert _restore(main, archive_id) == 0
        restored = main / "untracked" / "linked-dir" / "shared.txt"
        assert restored.read_text() == "shared"
        assert restored.stat().st_nlink == 1

    def test_n872_a_local_git_clone_with_hard_linked_objects_is_evacuated(self, main: Path) -> None:
        """A scratch clone of the project is evacuated, restores whole and passes ``git fsck``."""
        now = time.time() + 3 * _DAY
        clone = _worktree(main) / "untracked" / "clone-of-main"
        git(main, "clone", "-q", str(main), str(clone))
        objects = [p for p in (clone / ".git" / "objects").rglob("*") if p.is_file()]
        assert any(p.stat().st_nlink > 1 for p in objects), "the clone made no hard links"
        os.utime(clone, (now - 5 * _DAY, now - 5 * _DAY))

        result = _evacuate(main, now)

        assert result.evacuated, result.lines
        (archive_id,) = _ids(result)
        assert not clone.exists()
        assert _restore(main, archive_id) == 0
        restored = main / "untracked" / "clone-of-main"
        git(restored, "fsck", "--strict")
        assert git(restored, "rev-parse", "HEAD") == git(main, "rev-parse", "HEAD")

    def _held_clone(self, main: Path, now: float) -> Path:
        clone = _worktree(main) / "untracked" / "work-clone"
        git(main, "clone", "-q", str(main), str(clone))
        os.utime(clone, (now - 5 * _DAY, now - 5 * _DAY))
        return clone

    def _assert_held_whole(self, main: Path, result: Evacuation, clone: Path) -> str:
        assert not result.evacuated
        assert _ids(result) == []
        assert clone.exists()
        assert (clone / ".git").exists()
        assert _worktree(main).exists()
        return "\n".join(result.lines)

    def test_a_clone_with_an_unpushed_commit_is_held(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        clone = self._held_clone(main, now)
        (clone / "new.txt").write_text("only here")
        git(clone, "add", "new.txt")
        git(clone, "commit", "-q", "-m", "unpushed")

        text = self._assert_held_whole(main, _evacuate(main, now), clone)

        assert "untracked/work-clone: held, PROTECTED: " in text
        assert "commit tip(s) no live-verified remote tip contains" in text
        assert (clone / "new.txt").read_text() == "only here"

    def test_a_clone_with_a_dirty_tracked_file_is_held(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        clone = self._held_clone(main, now)
        tracked = next(line for line in git(clone, "ls-files").splitlines() if line.strip()).strip()
        (clone / tracked).write_text("edited and not committed")

        text = self._assert_held_whole(main, _evacuate(main, now), clone)

        assert "untracked/work-clone: held, PROTECTED: " in text
        assert (clone / tracked).read_text() == "edited and not committed"

    def test_a_clone_with_a_stash_is_held(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        clone = self._held_clone(main, now)
        tracked = next(line for line in git(clone, "ls-files").splitlines() if line.strip()).strip()
        (clone / tracked).write_text("stashed work")
        git(clone, "stash", "push", "-q", "-m", "keep-me")

        text = self._assert_held_whole(main, _evacuate(main, now), clone)

        assert "untracked/work-clone: held, PROTECTED: " in text
        assert "a stash" in text
        assert "keep-me" in git(clone, "stash", "list")

    def test_an_unreadable_project_holds_a_loose_repository(
        self, main: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import claude_code_hooks_daemon.daemon.worktree_evacuate as module

        now = time.time() + 3 * _DAY
        clone = self._held_clone(main, now)
        original = module._judge_directories
        monkeypatch.setattr(
            module,
            "_judge_directories",
            lambda root, walked, _read: original(root, walked, lambda: None),
        )

        text = self._assert_held_whole(main, _evacuate(main, now), clone)

        assert "untracked/work-clone: held, " in text
        assert "NOT_CLASSIFIED" in text or "STUCK" in text

    def test_a_plain_notes_directory_is_archived(self, main: Path) -> None:
        now = time.time() + 3 * _DAY
        _old(_worktree(main) / "untracked" / "notes" / "n.md", b"notes", now)

        result = _evacuate(main, now)

        assert result.evacuated, result.lines
        assert len(_ids(result)) == 1
        assert not (_worktree(main) / "untracked" / "notes").exists()
