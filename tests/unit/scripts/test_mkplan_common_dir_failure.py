"""``mkplan.bash`` must not hide a failed git common-dir lookup (GitHub #981).

``resolve_meta_dir`` reads the MAIN checkout's config, found through ``git
rev-parse --git-common-dir``. When that lookup failed inside a linked worktree
the script silently fell back to the worktree's own config and could put a plan
in the wrong store. A failure inside a checkout must now stop the run with
git's message; a directory that is not a git checkout falls back to itself.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout

_SHELL_TIMEOUT = Timeout.QA_TEST_TIMEOUT

_REPO_ROOT = Path(__file__).resolve().parents[3]
_TEMPLATE = (
    _REPO_ROOT / "src" / "claude_code_hooks_daemon" / "install" / "templates" / "mkplan.bash"
)
_PLAN_ASSETS = _REPO_ROOT / "CLAUDE" / "Plan"

_SHIM_MESSAGE = "fatal: shim refuses the common-dir lookup"
_SHIM = f"""#!/usr/bin/env bash
for arg in "$@"; do
    if [[ "$arg" == "--git-common-dir" ]]; then
        echo "{_SHIM_MESSAGE}" >&2
        exit 128
    fi
done
exec "$REAL_GIT" "$@"
"""


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=_SHELL_TIMEOUT,
    )
    return result.stdout.strip()


def _install_scaffolder(checkout: Path) -> None:
    plan_dir = checkout / "CLAUDE" / "Plan"
    plan_dir.mkdir(parents=True, exist_ok=True)
    script = plan_dir / "mkplan.bash"
    script.write_bytes(_TEMPLATE.read_bytes())
    script.chmod(0o755)
    for asset in _PLAN_ASSETS.glob("_*"):
        if asset.is_file():
            (plan_dir / asset.name).write_bytes(asset.read_bytes())


@pytest.fixture
def failing_git_env(tmp_path: Path) -> dict[str, str]:
    """An environment whose ``git`` fails only for ``--git-common-dir``."""
    real_git = subprocess.run(
        ["bash", "-c", "command -v git"], capture_output=True, text=True, check=True
    ).stdout.strip()
    shim_dir = tmp_path / "shim"
    shim_dir.mkdir()
    shim = shim_dir / "git"
    shim.write_text(_SHIM)
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    return {**os.environ, "REAL_GIT": real_git, "PATH": f"{shim_dir}:{os.environ['PATH']}"}


@pytest.fixture
def primary(tmp_path: Path) -> Path:
    """A repo whose own config asks for the plans branch (a different store)."""
    repo = tmp_path / "primary"
    _install_scaffolder(repo)
    _git(repo, "init", "--quiet")
    _git(repo, "config", "user.email", "mkplan-tester@test.invalid")
    _git(repo, "config", "user.name", "Mkplan Tester")
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "-m", "seed")
    _git(repo, "config", "--local", "hooksdaemon.latestPlanNumber", "208")
    config = repo / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True)
    config.write_text("version: '2.0'\nplan_workflow:\n  enabled: true\n  storage: hybrid\n")
    return repo


@pytest.fixture
def linked(primary: Path, tmp_path: Path) -> Path:
    """A linked worktree carrying no config of its own (so it would mean ``tree``)."""
    worktree = tmp_path / "linked"
    _git(primary, "worktree", "add", "--quiet", str(worktree), "-b", "side")
    return worktree


def _run(checkout: Path, env: dict[str, str] | None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(checkout / "CLAUDE" / "Plan" / "mkplan.bash"), "wrong-store"],
        capture_output=True,
        text=True,
        check=False,
        cwd=checkout,
        env=env,
        timeout=_SHELL_TIMEOUT,
    )


class TestCommonDirLookupFailure:
    def test_failure_in_linked_worktree_is_fatal_and_shows_gits_message(
        self, primary: Path, linked: Path, failing_git_env: dict[str, str]
    ) -> None:
        result = _run(linked, failing_git_env)

        assert result.returncode != 0
        assert _SHIM_MESSAGE in result.stderr

    def test_failure_in_linked_worktree_writes_no_plan_to_the_wrong_store(
        self, primary: Path, linked: Path, failing_git_env: dict[str, str]
    ) -> None:
        _run(linked, failing_git_env)

        assert not list((linked / "CLAUDE" / "Plan").glob("00209-*"))
        assert not list((primary / "CLAUDE" / "Plan").glob("00209-*"))
        assert _git(primary, "config", "--local", "hooksdaemon.latestPlanNumber") == "208"

    def test_working_lookup_still_reads_the_main_checkouts_config(
        self, primary: Path, linked: Path
    ) -> None:
        """Control: with git healthy the main checkout's hybrid config is honoured."""
        result = _run(linked, None)

        assert result.returncode != 0
        assert "hooks-daemon CLI" in result.stderr


class TestPlainDirectory:
    def test_non_git_directory_is_refused_by_the_earlier_check(self, tmp_path: Path) -> None:
        """A directory that is no git checkout is refused before the common-dir lookup runs."""
        plain = tmp_path / "plain"
        _install_scaffolder(plain)
        (plain / ".claude").mkdir()
        (plain / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\nplan_workflow:\n  enabled: true\n  storage: hybrid\n"
        )

        result = _run(plain, None)

        # The script's own non-git diagnosis is reported, not a common-dir failure.
        assert result.returncode != 0
        assert "is not inside a git repository" in result.stderr
        assert _SHIM_MESSAGE not in result.stderr
