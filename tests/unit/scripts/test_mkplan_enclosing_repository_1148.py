"""``mkplan.bash`` does not silently number a plan from an enclosing repository (GitHub #1148).

A project copy without a git repository of its own, inside another checkout, took its plan number
from that checkout and advanced its counter. Where the enclosing repository ignores the copy the
script stops. A project kept in a subfolder of its repository works, and the script says which
repository it uses.
"""

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout

_REPO_ROOT = Path(__file__).resolve().parents[3]
_TEMPLATE = (
    _REPO_ROOT / "src" / "claude_code_hooks_daemon" / "install" / "templates" / "mkplan.bash"
)
_COUNTER_KEY = "hooksdaemon.latestPlanNumber"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=Timeout.QA_TEST_TIMEOUT,
    ).stdout.strip()


def _deploy(project: Path, plan: str = "CLAUDE/Plan") -> Path:
    """The scaffolder and its assets in the plan folder of ``project``."""
    plan_dir = project / plan
    plan_dir.mkdir(parents=True)
    for asset in (_REPO_ROOT / "CLAUDE" / "Plan").glob("_*"):
        if asset.is_file():
            (plan_dir / asset.name).write_bytes(asset.read_bytes())
    script = plan_dir / "mkplan.bash"
    script.write_bytes(_TEMPLATE.read_bytes())
    script.chmod(0o755)
    return plan_dir


@pytest.fixture
def outer(tmp_path: Path) -> Path:
    """A repository that ignores ``untracked/``, its plan counter at 41."""
    root = tmp_path / "outer"
    root.mkdir()
    _git(root, "init", "--quiet")
    _git(root, "config", "--local", _COUNTER_KEY, "41")
    (root / ".gitignore").write_text("untracked/\n")
    return root


def _run(plan_dir: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(plan_dir / "mkplan.bash"), "probe-plan"],
        capture_output=True,
        text=True,
        check=False,
        cwd=plan_dir,
        env={**os.environ, **env},
        timeout=Timeout.QA_TEST_TIMEOUT,
    )


def _counter(repo: Path) -> str:
    return _git(repo, "config", "--local", "--get", _COUNTER_KEY)


@pytest.mark.parametrize(("plan", "marker"), [("CLAUDE/Plan", False), ("docs/plans", True)])
def test_an_ignored_copy_is_refused(outer: Path, plan: str, marker: bool) -> None:
    copy = outer / "untracked" / "copy"
    plan_dir = _deploy(copy, plan)
    if marker:
        (copy / ".claude").mkdir()
    result = _run(plan_dir)
    assert result.returncode != 0
    assert str(outer) in result.stderr
    assert "git init" in result.stderr
    assert _counter(outer) == "41"
    assert not list(plan_dir.glob("0*"))


def test_an_explicit_plan_folder_is_a_choice(outer: Path) -> None:
    plan_dir = _deploy(outer / "untracked" / "copy")
    result = _run(plan_dir, MKPLAN_PLAN_DIR=str(plan_dir))
    assert result.returncode == 0, result.stderr
    assert (plan_dir / "00042-probe-plan").is_dir()


def test_a_project_in_a_subfolder_is_told_the_repository(outer: Path) -> None:
    plan_dir = _deploy(outer / "apps" / "shop")
    result = _run(plan_dir)
    assert result.returncode == 0, result.stderr
    assert (plan_dir / "00042-probe-plan").is_dir()
    assert f"uses the plan counter of the repository {outer}" in result.stderr


@pytest.mark.parametrize("ignored", [True, False])
def test_a_project_that_is_the_repository_hears_nothing(outer: Path, ignored: bool) -> None:
    if ignored:
        (outer / ".gitignore").write_text("CLAUDE/\n")
    plan_dir = _deploy(outer)
    result = _run(plan_dir)
    assert result.returncode == 0, result.stderr
    assert "of the repository" not in result.stderr


def test_a_copy_with_its_own_repository_counts_for_itself(outer: Path) -> None:
    copy = outer / "untracked" / "copy"
    plan_dir = _deploy(copy)
    _git(copy, "init", "--quiet")
    result = _run(plan_dir)
    assert result.returncode == 0, result.stderr
    assert (plan_dir / "00001-probe-plan").is_dir()
    assert _counter(outer) == "41"
