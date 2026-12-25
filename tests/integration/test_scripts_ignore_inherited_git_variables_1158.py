"""A script acts on its own project whatever repository its caller names (GitHub #1158).

Git sets GIT_DIR for the hooks it runs, and `git -C <dir>` does not win over it. A plan made from
such a place raised the counter of the other repository, and a provision run would have added its
remote there. Each script clears the variables before its first command.

The CLI wrapper is not among them: a commit hook may call it for the index of a partial commit,
which GIT_INDEX_FILE names.
"""

import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from tests.integration.test_provision_sh import Provisioning, fresh

__all__ = ["fresh"]

_REPO_ROOT = Path(__file__).resolve().parents[2]
_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")
_CLEARS = "unset " + " ".join(_VARIABLES)
_TEMPLATES = Path("src/claude_code_hooks_daemon/install/templates")
_SKILL = Path("src/claude_code_hooks_daemon/skills/hooks-daemon/scripts")
_SCRIPTS = [
    Path("CLAUDE/Plan/mkplan.bash"),
    Path("CLAUDE/Routine/mkroutine.bash"),
    Path("init.sh"),
    Path("install.sh"),
    Path("provision.sh"),
    Path("scripts/debug_hooks.sh"),
    Path("scripts/dummy-client-branch-channel-proof.sh"),
    Path("scripts/dummy-client-repo.sh"),
    Path("scripts/health_check.sh"),
    Path("scripts/install_version.sh"),
    Path("scripts/setup_worktree.sh"),
    Path("scripts/upgrade.sh"),
    Path("scripts/upgrade_version.sh"),
    _TEMPLATES / "mkplan.bash",
    _SKILL / "install.sh",
    _SKILL / "optimise-invoke.sh",
    _SKILL / "upgrade.sh",
]


def _git(repo: Path, *args: str) -> str:
    env = {name: value for name, value in os.environ.items() if name not in _VARIABLES}
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
        timeout=Timeout.QA_TEST_TIMEOUT,
    ).stdout.strip()


@pytest.mark.parametrize("script", _SCRIPTS, ids=str)
def test_the_variables_are_cleared_before_the_first_command(script: Path) -> None:
    lines = [
        line
        for line in (_REPO_ROOT / script).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert re.fullmatch(r"set -euo pipefail", lines[0]), lines[0]
    assert lines[1] == _CLEARS


@pytest.fixture
def other(tmp_path: Path) -> Iterator[Path]:
    """A repository with a commit and high counters, which must come out as it went in."""
    root = tmp_path / "other"
    root.mkdir()
    _git(root, "init", "--quiet")
    _git(root, "config", "--local", "hooksdaemon.latestPlanNumber", "900")
    _git(root, "config", "--local", "hooksdaemon.latestRoutineNumber", "900")
    (root / "kept.txt").write_text("kept\n", encoding="utf-8")
    _git(root, "add", "kept.txt")
    _git(root, "-c", "user.name=a", "-c", "user.email=a@example.invalid", "commit", "-qm", "one")
    before = _state(root)
    yield root
    assert _state(root) == before


def _state(repo: Path) -> tuple[str, ...]:
    return (
        (repo / ".git" / "config").read_text(encoding="utf-8"),
        _git(repo, "for-each-ref"),
        _git(repo, "rev-parse", "HEAD"),
        _git(repo, "status", "--porcelain"),
    )


@pytest.mark.parametrize(
    ("script", "folder", "number"),
    [
        (_TEMPLATES / "mkplan.bash", "CLAUDE/Plan", "latestPlanNumber"),
        (Path("CLAUDE/Routine/mkroutine.bash"), "CLAUDE/Routine", "latestRoutineNumber"),
    ],
    ids=["plan", "routine"],
)
def test_a_new_folder_is_numbered_from_its_own_repository(
    tmp_path: Path, other: Path, script: Path, folder: str, number: str
) -> None:
    project = tmp_path / "project"
    target = project / folder
    target.mkdir(parents=True)
    _git(project, "init", "--quiet")
    _git(project, "config", "--local", f"hooksdaemon.{number}", "5")
    for asset in (_REPO_ROOT / folder).glob("_*"):
        if asset.is_file():
            (target / asset.name).write_bytes(asset.read_bytes())
    copy = target / script.name
    copy.write_bytes((_REPO_ROOT / script).read_bytes())
    result = subprocess.run(
        ["bash", str(copy), "probe-one"],
        capture_output=True,
        text=True,
        check=False,
        cwd=project,
        env={**os.environ, "GIT_DIR": str(other / ".git")},
        timeout=Timeout.QA_TEST_TIMEOUT,
    )
    assert result.returncode == 0, result.stderr
    assert (target / "00006-probe-one").is_dir()
    assert _git(project, "config", "--local", "--get", f"hooksdaemon.{number}") == "6"


def test_a_provision_run_leaves_the_other_repository_alone(
    fresh: Provisioning, other: Path
) -> None:
    result = fresh.provision({"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)})
    assert result.returncode == 0, result.stdout + result.stderr
    assert (fresh.clone / ".git").exists()
