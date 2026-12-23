"""The automatic reap after a merge touches only the merged branch's own worktree.

Plan 00665 Task 3.2a, design section 8. ``done_worktree_reap.reap_after_merge`` is what
``cleanup_after_merge`` calls: it reaps the worktree of the one merged branch, and only
once ``reap_grace_minutes`` (default 60) have passed since the merge with the worktree
still not in use. Other done worktrees are left to the sweep or a run by hand.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from tests.support.done_worktree import (
    LATER,
    NAME,
    add_done_worktree,
    git_environment,
    make_repo,
    real_device,
    write,
)

OTHER = "agent-done-2"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def two_done(tmp_path: Path) -> tuple[Path, Path, Path]:
    repo = make_repo(tmp_path)
    first = add_done_worktree(repo)
    second = add_done_worktree(repo, OTHER, tracked="two.txt")
    write(first / "untracked" / "scratch" / "n.log")
    write(second / "untracked" / "scratch" / "n.log")
    return repo, first, second


def _run(
    repo: Path, *, merged_ago_minutes: float, in_use: dict[int, Path] | None = None
) -> list[str]:
    from claude_code_hooks_daemon.core.done_worktree_reap import reap_after_merge

    now = time.time() + LATER
    return list(
        reap_after_merge(
            repo,
            NAME,
            merged_at=now - merged_ago_minutes * 60,
            now_fn=lambda: now,
            device_of_fn=real_device,
            own_worktree_fn=lambda: None,
            process_cwds_fn=lambda: in_use if in_use is not None else {1: Path("/x")},
        )
    )


def test_inside_the_grace_period_nothing_is_reaped(two_done: tuple[Path, Path, Path]) -> None:
    repo, first, second = two_done

    lines = _run(repo, merged_ago_minutes=10)

    assert first.is_dir()
    assert second.is_dir()
    assert any("grace" in line for line in lines), lines


def test_after_the_grace_period_only_the_merged_branchs_worktree_is_reaped(
    two_done: tuple[Path, Path, Path],
) -> None:
    repo, first, second = two_done

    lines = _run(repo, merged_ago_minutes=120)

    assert not first.exists()
    assert second.is_dir()
    assert any(line.startswith("REAPED") and NAME in line for line in lines), lines


def test_after_the_grace_period_a_worktree_still_in_use_is_kept(
    two_done: tuple[Path, Path, Path],
) -> None:
    repo, first, _second = two_done

    lines = _run(repo, merged_ago_minutes=120, in_use={4242: first})

    assert first.is_dir()
    assert any("in use" in line for line in lines), lines
