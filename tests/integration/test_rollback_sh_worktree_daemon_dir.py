"""`rollback.sh` records and restores the ref of a daemon dir whose `.git` is a file.

A daemon clone that is a linked worktree (or submodule) stores `.git` as a
file. `[ -d "$daemon_dir/.git" ]` made `create_state_snapshot` record
`git_ref: "unknown"` and `restore_state_snapshot` skip the checkout, so a
snapshot rollback never put the code back (issue #483).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Final

from tests.load_scaling import scaled_seconds

_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
_ROLLBACK_SH: Final[Path] = _REPO_ROOT / "scripts" / "install" / "rollback.sh"
_GIT: Final[str] = shutil.which("git") or "/usr/bin/git"
_BASH: Final[str] = shutil.which("bash") or "/bin/bash"
_TIMEOUT_SECONDS: Final[int] = 60
_ENV: Final[dict[str, str]] = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "PATH": "/usr/bin:/bin:/usr/local/bin",
}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, "-c", "user.name=t", "-c", "user.email=t@x.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env=_ENV,
        timeout=scaled_seconds(_TIMEOUT_SECONDS),
    ).stdout.strip()


def _worktree_daemon(tmp_path: Path) -> tuple[Path, Path]:
    """A project whose daemon dir is a linked worktree on tag v1.0.0, with v1.1.0 above."""
    source = tmp_path / "daemon-src"
    source.mkdir()
    _git(source, "init", "-q", "-b", "main")
    _git(source, "commit", "-q", "--allow-empty", "-m", "v1")
    _git(source, "tag", "v1.0.0")
    _git(source, "commit", "-q", "--allow-empty", "-m", "v1.1")
    _git(source, "tag", "v1.1.0")
    project = tmp_path / "project"
    (project / ".claude").mkdir(parents=True)
    daemon = project / ".claude" / "hooks-daemon"
    _git(source, "worktree", "add", "-q", "--detach", str(daemon), "v1.0.0")
    assert (daemon / ".git").is_file(), "fixture did not produce a .git FILE"
    return project, daemon


def _bash(script: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run ``script`` with rollback.sh sourced and no venv to resolve (none is needed)."""
    prelude = (
        f"set -euo pipefail\nresolve_existing_venv_python() {{ :; }}\nsource '{_ROLLBACK_SH}'\n"
    )
    return subprocess.run(
        [_BASH, "-c", f"{prelude}{script}"],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        env={**_ENV, "HOME": str(cwd)},
        timeout=scaled_seconds(_TIMEOUT_SECONDS),
    )


def _snapshot(project: Path, daemon: Path) -> str:
    result = _bash(f"create_state_snapshot '{project}' '{daemon}' normal", project)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip().splitlines()[-1]


def test_a_snapshot_records_the_ref_of_a_worktree_daemon_dir(tmp_path: Path) -> None:
    project, daemon = _worktree_daemon(tmp_path)
    snapshot_id = _snapshot(project, daemon)
    manifest = daemon / "untracked" / "upgrade-snapshots" / snapshot_id / "manifest.json"
    recorded = json.loads(manifest.read_text(encoding="utf-8"))["git_ref"]
    assert recorded == _git(daemon, "rev-parse", "v1.0.0^{commit}")


def test_a_restore_puts_a_worktree_daemon_dir_back_on_the_recorded_ref(tmp_path: Path) -> None:
    project, daemon = _worktree_daemon(tmp_path)
    snapshot_id = _snapshot(project, daemon)
    _git(daemon, "checkout", "-q", "v1.1.0")
    result = _bash(f"restore_state_snapshot '{project}' '{daemon}' '{snapshot_id}' normal", project)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _git(daemon, "rev-parse", "HEAD") == _git(daemon, "rev-parse", "v1.0.0^{commit}")
