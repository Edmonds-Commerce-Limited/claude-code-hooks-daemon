"""`project_detection.sh` accepts a repository whose `.git` is a FILE (issue #483).

A linked git worktree or a submodule stores `.git` as a file pointing at the
real git dir. `[ -d .git ]` rejected those, so `/hooks-daemon upgrade` refused
to run in a project that is a linked worktree: Layer 2's
`validate_project_structure "$PROJECT_ROOT" "true"` printed "No .git directory
found" after Layer 1 had already moved the daemon clone to the target tag.

The tests build a real linked worktree with git and source the real library.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Final

import pytest

from tests.load_scaling import scaled_seconds

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
_PROJECT_DETECTION_SH: Final[Path] = _REPO_ROOT / "scripts" / "install" / "project_detection.sh"
_GIT: Final[str] = shutil.which("git") or "/usr/bin/git"
_BASH: Final[str] = shutil.which("bash") or "/bin/bash"
_TIMEOUT_SECONDS: Final[int] = 30
_GIT_ENV: Final[dict[str, str]] = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "PATH": "/usr/bin:/bin:/usr/local/bin",
}


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        [_GIT, "-c", "user.name=t", "-c", "user.email=t@x.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env=_GIT_ENV,
        timeout=scaled_seconds(_TIMEOUT_SECONDS),
    )


def _linked_worktree(root: Path) -> Path:
    """A linked worktree of a fresh repository: its `.git` is a file."""
    main = root / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(main, "commit", "-q", "--allow-empty", "-m", "seed")
    worktree = root / "wt"
    _git(main, "worktree", "add", "-q", "--detach", str(worktree))
    assert (worktree / ".git").is_file(), "fixture did not produce a .git FILE"
    return worktree


def _run(cwd: Path, script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_BASH, "-c", f'source "{_PROJECT_DETECTION_SH}"\n{script}'],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(cwd)},
        timeout=scaled_seconds(_TIMEOUT_SECONDS),
    )


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    project = _linked_worktree(tmp_path)
    (project / ".claude").mkdir()
    return project


def test_validate_project_structure_accepts_a_linked_worktree(worktree: Path) -> None:
    result = _run(worktree, f'validate_project_structure "{worktree}" true; echo rc=$?')
    assert "rc=0" in result.stdout, result.stdout + result.stderr


def test_validate_project_structure_still_rejects_a_project_without_git(tmp_path: Path) -> None:
    (tmp_path / ".claude").mkdir()
    result = _run(tmp_path, f'validate_project_structure "{tmp_path}" true; echo rc=$?')
    assert result.returncode == 1
    assert "rc=0" not in result.stdout
    assert "No .git " in result.stderr + result.stdout


def test_detect_project_root_current_dir_accepts_a_linked_worktree(worktree: Path) -> None:
    result = _run(worktree, "detect_project_root_current_dir; echo rc=$?")
    assert result.stdout.splitlines() == [str(worktree), "rc=0"], result.stdout + result.stderr


def test_detect_project_root_fallback_accepts_a_worktree_daemon_clone(tmp_path: Path) -> None:
    """No config, so only the fallback signal (`.claude/hooks-daemon/.git`) applies."""
    project = tmp_path / "project"
    (project / ".claude").mkdir(parents=True)
    source = tmp_path / "daemon-src"
    source.mkdir()
    _git(source, "init", "-q", "-b", "main")
    _git(source, "commit", "-q", "--allow-empty", "-m", "seed")
    _git(source, "worktree", "add", "-q", "--detach", str(project / ".claude" / "hooks-daemon"))
    result = _run(project, "detect_project_root; echo rc=$?")
    assert result.stdout.splitlines() == [str(project), "rc=0"], result.stdout + result.stderr
