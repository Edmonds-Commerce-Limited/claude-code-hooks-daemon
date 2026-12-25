"""The upgrade reports a git or config it cannot read, and never takes it for an answer (#1175)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests.integration.test_rollback_sh_worktree_daemon_dir import _bash, _worktree_daemon
from tests.integration.test_upgrade_early_refusal_restores_clone import (
    _daemon_clone_on_target,
    _direct,
    _env,
    _project,
)
from tests.integration.test_upgrade_sh_unattended import _build, _git

_BROKEN = "daemon: [not closed\n"


def _without_yaml(tmp_path: Path) -> dict[str, str]:
    """A Python that has no PyYAML, as on many client machines."""
    python = tmp_path / "python3-bare"
    python.write_text(f'#!/bin/bash\nexec "{sys.executable}" -S -E "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    return {"HOOKS_DAEMON_PYTHON": str(python)}


@pytest.mark.parametrize(("flags", "status"), [((), 1), (("--unattended",), 5)])
def test_a_config_that_cannot_be_read_stops_the_upgrade(
    tmp_path: Path, flags: tuple[str, ...], status: int
) -> None:
    fixture = _build(tmp_path)
    (fixture.project / ".claude" / "hooks-daemon.yaml").write_text(_BROKEN, encoding="utf-8")
    _git(fixture.project, "add", ".claude/hooks-daemon.yaml")
    _git(fixture.project, "commit", "-q", "-m", "config")
    head = fixture.head()

    result = fixture.run(*flags, "v1.1.0")

    assert result.returncode == status, result.stdout + result.stderr
    assert "could not be read" in result.stderr
    assert "while parsing a flow sequence" in result.stderr, "the cause is shown"
    assert fixture.head() == head
    assert not fixture.flags_out.exists()


@pytest.mark.parametrize("text", ["", "daemon:\n", "daemon:\n  self_install_mode: false\n"])
@pytest.mark.parametrize("bare", [True, False])
def test_a_client_upgrades_with_and_without_a_yaml_module(
    tmp_path: Path, text: str, bare: bool
) -> None:
    fixture = _build(tmp_path)
    (fixture.project / ".claude" / "hooks-daemon.yaml").write_text(text, encoding="utf-8")

    result = fixture.run("v1.1.0", extra_env=_without_yaml(tmp_path) if bare else {})

    assert result.returncode == 0, result.stdout + result.stderr
    assert fixture.flags_out.exists()


@pytest.mark.parametrize("line", ["self_install_mode: true", "self_install_mode: True  # here"])
def test_a_python_without_yaml_still_refuses_the_daemons_own_repository(
    tmp_path: Path, line: str
) -> None:
    fixture = _build(tmp_path)
    config = fixture.project / ".claude" / "hooks-daemon.yaml"
    config.write_text(f"daemon:\n  {line}\n", encoding="utf-8")

    result = fixture.run("v1.1.0", extra_env=_without_yaml(tmp_path))

    assert result.returncode == 1, result.stdout + result.stderr
    assert "self-install mode" in result.stderr
    assert not fixture.flags_out.exists()


def test_a_snapshot_without_a_readable_commit_is_refused(tmp_path: Path) -> None:
    project, daemon = _worktree_daemon(tmp_path)
    (daemon / ".git").write_text("gitdir: /nowhere/at/all\n", encoding="utf-8")

    result = _bash(f"create_state_snapshot '{project}' '{daemon}' normal", project)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "not a git repository" in result.stderr, "git's own message is shown"
    assert not (daemon / "untracked").exists()


def test_an_upgrade_that_could_not_be_rolled_back_does_not_start(tmp_path: Path) -> None:
    project = _project(tmp_path, git="worktree")
    daemon = _daemon_clone_on_target(tmp_path, project)
    # A HEAD on a branch without a commit: git reads the repository, but has no commit to name.
    _git(daemon, "symbolic-ref", "HEAD", "refs/heads/unborn")

    result = _direct(project, daemon, _env(tmp_path))

    assert result.returncode == 1, result.stdout
    assert "could not be rolled back" in result.stdout
    assert "Needed a single revision" in result.stdout, "git's own message is shown"
    assert "Step 3" not in result.stdout
