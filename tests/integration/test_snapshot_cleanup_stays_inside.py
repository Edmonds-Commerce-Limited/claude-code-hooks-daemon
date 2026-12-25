"""The cleanup of old upgrade snapshots removes nothing outside the snapshot folder.

It read its list of folders as shell words. A project path with a space was split, and a
path with ``[1]`` was matched against its neighbours, so the recursive removal was handed
folders that are no snapshots.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.integration.test_rollback_sh_worktree_daemon_dir import _bash, _worktree_daemon

_NAMES = [f"2026010{day}_000000" for day in range(1, 6)]


def _work(folder: Path) -> Path:
    """A folder with a file somebody needs."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "work.txt").write_text("work\n", encoding="utf-8")
    return folder / "work.txt"


def _snapshots(daemon: Path, names: list[str]) -> Path:
    base = daemon / "untracked" / "upgrade-snapshots"
    for name in names:
        (base / name).mkdir(parents=True)
        (base / name / "manifest.json").write_text("{}\n", encoding="utf-8")
    return base


def _left(base: Path) -> list[str]:
    return sorted(entry.name for entry in base.iterdir())


@pytest.mark.parametrize(
    ("parent", "neighbour"),
    [
        ("plain", "other"),
        ("my project", "my"),
        ("my\tproject", "my"),
        ("my\nproject", "my"),
        ("proj[1]", "proj1"),
        ("proj?", "projX"),
        ("proj*", "project"),
    ],
)
def test_only_the_oldest_snapshots_go(tmp_path: Path, parent: str, neighbour: str) -> None:
    base = tmp_path / parent
    base.mkdir()
    project, daemon = _worktree_daemon(base)
    snapshots = _snapshots(daemon, _NAMES)
    # The neighbour is a whole project of its own, with snapshots of the same names.
    kept = _work(tmp_path / neighbour)
    theirs = _snapshots(tmp_path / neighbour / "project" / ".claude" / "hooks-daemon", _NAMES)

    result = _bash(f"cleanup_old_snapshots '{daemon}' 3", project)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _left(snapshots) == _NAMES[2:]
    assert kept.exists(), "a folder beside the project was removed"
    assert _left(theirs) == _NAMES, "snapshots of another project were removed"


def test_five_snapshots_in_a_row_leave_the_neighbour_alone(tmp_path: Path) -> None:
    """One snapshot is made and then the old ones are cleaned up, keeping three.

    With up to three snapshots the cleanup returns early: the fourth is the first to remove one.
    """
    base = tmp_path / "my project"
    base.mkdir()
    project, daemon = _worktree_daemon(base)
    kept = _work(tmp_path / "my")
    # What the second half of the split path names, seen from the project.
    below = _work(project / "project" / "project" / ".claude" / "hooks-daemon" / "untracked")
    upgrades = "\n".join(
        f"_hp_timestamp() {{ echo '2026010{day}_000000'; }}\n"
        f"create_state_snapshot '{project}' '{daemon}' normal\n"
        f"cleanup_old_snapshots '{daemon}' 3"
        for day in range(1, 6)
    )

    result = _bash(upgrades, project)

    assert result.returncode == 0, result.stdout + result.stderr
    assert kept.exists(), "a folder beside the project was removed"
    assert below.exists()
    assert _left(daemon / "untracked" / "upgrade-snapshots") == _NAMES[2:]


def test_a_folder_that_is_no_snapshot_is_left(tmp_path: Path) -> None:
    project, daemon = _worktree_daemon(tmp_path)
    snapshots = _snapshots(daemon, [*_NAMES, "0-kept-by-hand", "20260101_000000.old"])

    result = _bash(f"cleanup_old_snapshots '{daemon}' 3", project)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _left(snapshots) == sorted([*_NAMES[2:], "0-kept-by-hand", "20260101_000000.old"])
