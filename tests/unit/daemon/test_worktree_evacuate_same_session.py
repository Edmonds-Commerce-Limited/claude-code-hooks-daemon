"""Evacuation into the main checkout's existing directory for the same session (Plan 00646 Task 2.10, N825).

The same session started in two checkouts holds two differently timestamped
directories. Restore resolves a record's session directory by the name the
record carries and never creates it, so a second same-id twin would be
unrestorable. The children are archived under the EXISTING directory's name
instead, so they come back there once the worktree is gone. Every test runs on
a real repository, a real linked worktree, the real classification, archive
store and GNU tar.
"""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.support.scratch_tree import build_git_project, git

from claude_code_hooks_daemon.core.scratch_session import (
    MANIFEST_NAME,
    ensure_session_dir,
    read_manifest,
)
from claude_code_hooks_daemon.daemon.cli import build_parser
from claude_code_hooks_daemon.daemon.worktree_evacuate import (
    EvacuateSeams,
    Evacuation,
    evacuate_scratch,
)

_DAY = 86400.0
_NAME = "agent-sessions"
_RELATIVE = f"untracked/worktrees/{_NAME}"
_SESSION = "s-20261121T000000Z-abcdefgh"
_SESSION_ID = "abcdefgh-1234-5678"
_EXISTING = "s-20261122T000000Z-abcdefgh"
_OTHER_ID = "zyxwvuts-1234-5678"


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


def _scratch(main: Path) -> Path:
    return main / _RELATIVE / "untracked" / "scratch"


def _main_scratch(main: Path) -> Path:
    return main / "untracked" / "scratch"


def _old(path: Path, content: bytes, now: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    for item in (path, *path.parents):
        os.utime(item, (now - 5 * _DAY, now - 5 * _DAY))
        if item.name == "scratch":
            break


def _worktree_session(main: Path, now: float) -> None:
    ensure_session_dir(
        _scratch(main),
        _SESSION_ID,
        now=datetime.fromtimestamp(now - 6 * _DAY, UTC),
        checkout="the-worktree",
        branch=_NAME,
        name=_SESSION,
    )


def _main_session(main: Path, now: float, session_id: str = _SESSION_ID) -> Path:
    return ensure_session_dir(
        _main_scratch(main),
        session_id,
        now=datetime.fromtimestamp(now, UTC),
        checkout="main",
        branch=None,
        name=f"s-20261122T000000Z-{session_id[:8]}",
    ).path


@dataclass(frozen=True)
class _Target:
    name: str
    path: Path


def _evacuate(main: Path, now: float) -> Evacuation:
    return evacuate_scratch(
        main,
        _Target(_NAME, main / _RELATIVE),
        reap=True,
        seams=EvacuateSeams(
            confirm=lambda _relative, _gate: True,
            wall_clock=lambda: now,
            process_cwds=lambda: {1: Path("/elsewhere")},
        ),
    )


def _archive_ids(result: Evacuation) -> list[str]:
    return [
        line.split(" archive ", 1)[1].split(";", 1)[0]
        for line in result.lines
        if line.startswith("ARCHIVED")
    ]


def _restore(main: Path, archive_id: str) -> int:
    args = build_parser().parse_args(["scratch-sweep", "restore", archive_id])
    args.project_root = main
    code = args.func(
        args,
        wall_clock=time.time,
        process_cwds=lambda: {1: Path("/elsewhere")},
        confirm_apply=lambda _root, _notice: True,
    )
    assert isinstance(code, int)
    return code


def test_same_id_other_prefix_evacuates_into_the_existing_directory(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _worktree_session(main, now)
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)
    existing = _main_session(main, now)
    assert existing.name == _EXISTING
    before = (existing / MANIFEST_NAME).read_bytes()

    result = _evacuate(main, now)

    assert result.evacuated, result.lines
    (archive_id,) = _archive_ids(result)
    assert not (_scratch(main) / _SESSION).exists()
    assert not (_main_scratch(main) / _SESSION).exists()
    assert (existing / MANIFEST_NAME).read_bytes() == before
    manifest = read_manifest(existing)
    assert manifest is not None
    assert manifest.checkout == "main"

    shutil.rmtree(main / _RELATIVE)
    git(main, "worktree", "prune")
    assert _restore(main, archive_id) == 0
    assert (existing / "work" / "a.txt").read_bytes() == b"alpha"
    assert not (_main_scratch(main) / _SESSION).exists()


def test_a_child_name_collision_archives_the_worktree_entry_and_keeps_the_existing_one(
    main: Path,
) -> None:
    now = time.time() + 3 * _DAY
    _worktree_session(main, now)
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)
    existing = _main_session(main, now)
    (existing / "work").mkdir()
    (existing / "work" / "mine.txt").write_bytes(b"mine")

    result = _evacuate(main, now)

    assert result.evacuated, result.lines
    (archive_id,) = _archive_ids(result)
    text = "\n".join(result.lines)
    assert str(existing / "work") in text
    assert "move that one aside" in text
    assert (existing / "work" / "mine.txt").read_bytes() == b"mine"
    assert not (_scratch(main) / _SESSION).exists()

    shutil.rmtree(main / _RELATIVE)
    git(main, "worktree", "prune")
    assert _restore(main, archive_id) == 1
    (existing / "work").rename(existing / "work-aside")
    assert _restore(main, archive_id) == 0
    assert (existing / "work" / "a.txt").read_bytes() == b"alpha"
    assert (existing / "work-aside" / "mine.txt").read_bytes() == b"mine"


def test_a_child_name_collision_in_the_same_named_directory_is_archived(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _worktree_session(main, now)
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)
    existing = _main_scratch(main) / _SESSION
    (existing / "work").mkdir(parents=True)

    result = _evacuate(main, now)

    assert result.evacuated, result.lines
    (archive_id,) = _archive_ids(result)
    assert str(existing / "work") in "\n".join(result.lines)
    assert (existing / "work").is_dir()
    assert not (_scratch(main) / _SESSION).exists()
    assert archive_id


def test_a_child_already_archived_from_the_existing_directory_is_archived_again(
    main: Path,
) -> None:
    now = time.time() + 3 * _DAY
    _worktree_session(main, now)
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)
    existing = _main_session(main, now)
    first = _evacuate(main, now)
    assert first.evacuated, first.lines
    assert not (existing / "work").exists()

    _worktree_session(main, now)
    _old(_scratch(main) / _SESSION / "work" / "b.txt", b"beta", now)
    second = _evacuate(main, now)

    assert second.evacuated, second.lines
    (first_id,) = _archive_ids(first)
    (second_id,) = _archive_ids(second)
    assert first_id != second_id
    text = "\n".join(second.lines)
    assert str(existing / "work") in text
    assert "live archive" in text
    assert not (_scratch(main) / _SESSION).exists()


def test_a_different_session_id_still_gets_a_twin(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _worktree_session(main, now)
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)
    other = _main_session(main, now, _OTHER_ID)

    result = _evacuate(main, now)

    assert result.evacuated, result.lines
    (archive_id,) = _archive_ids(result)
    twin = read_manifest(_main_scratch(main) / _SESSION)
    assert twin is not None
    assert twin.session_id == _SESSION_ID
    assert list(other.iterdir()) == [other / MANIFEST_NAME]

    shutil.rmtree(main / _RELATIVE)
    git(main, "worktree", "prune")
    assert _restore(main, archive_id) == 0
    assert (_main_scratch(main) / _SESSION / "work" / "a.txt").read_bytes() == b"alpha"


def test_a_manifest_less_session_with_a_short_id_match_keeps_its_own_twin(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _old(_scratch(main) / _SESSION / "work" / "a.txt", b"alpha", now)
    existing = _main_session(main, now)

    result = _evacuate(main, now)

    assert result.evacuated, result.lines
    assert (_main_scratch(main) / _SESSION).is_dir()
    assert list(existing.iterdir()) == [existing / MANIFEST_NAME]


def test_a_malformed_session_name_is_not_a_session_container(main: Path) -> None:
    now = time.time() + 3 * _DAY
    _old(_scratch(main) / "s-20261121T000000Z-abc" / "a.txt", b"alpha", now)
    _main_session(main, now)

    result = _evacuate(main, now)

    assert result.evacuated, result.lines
    assert len(_archive_ids(result)) == 1
