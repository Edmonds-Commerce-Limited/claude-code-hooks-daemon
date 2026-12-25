"""An upgrade never installs into a repository that has no daemon (GitHub #871).

A project whose committed config names the daemon is the one case where the checkout is
cloned. Without that config the script stops and leaves the folder as it was.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from claude_code_hooks_daemon.constants import Timeout

_UPGRADE = Path(__file__).resolve().parents[2] / "scripts" / "upgrade.sh"


def test_a_repository_without_a_config_is_refused_and_untouched(tmp_path: Path) -> None:
    project = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(project)], check=True, timeout=Timeout.GIT_WORKTREE)
    (project / "README.md").write_text("another project\n")
    before = sorted(str(path) for path in project.rglob("*"))
    result = subprocess.run(
        ["bash", str(_UPGRADE), "--project-root", str(project), "v3.80.5"],
        capture_output=True,
        text=True,
        timeout=Timeout.REQUEST_LONG,
        cwd=project,
        # A clone would come from here, so one that is tried fails offline.
        env={**os.environ, "HOOKS_DAEMON_CLONE_URL": str(tmp_path / "absent")},
    )
    said = result.stdout + result.stderr
    assert result.returncode != 0
    assert "this project has no daemon installed" in said
    assert str(project) in said
    assert not (project / ".claude").exists()
    left = {path for path in map(str, project.rglob("*")) if "hooks-daemon" in path}
    assert not {path for path in left if path not in before and "lock" not in path}
