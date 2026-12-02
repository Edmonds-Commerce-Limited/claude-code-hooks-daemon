"""`stop` and `status` work on a config a newer release wrote; other commands stay strict.

A newer release regenerates ``.claude/hooks-daemon.yaml`` with keys an older
daemon's models do not know, and those models forbid unknown keys. The older
CLI's ``stop`` validated the whole config before looking for the daemon, so it
exited 1 without stopping anything, and ``provision.sh``, which must stop the
old daemon to switch to the new release, failed and rolled back: an upgrade
that could never complete. ``stop`` and ``status`` need only the project root,
so they no longer validate the config; every other command still does.

A real daemon, started with a valid config that is then given a key no
release knows, the way a newer release's config looks to an older daemon.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import Timeout
from tests.integration.test_a_daemon_of_a_symlinked_project_is_stoppable import (
    _CLI_MODULE,
    Tree,
    _gone,
    _running_daemon,
    _start_with_init_sh,
    _tree,
)

#: A key under a section whose model forbids unknown keys, which no release defines.
_NEWER_KEY = "zz_key_from_a_newer_release"
_NEWER_SECTION = f"branches:\n  wip:\n    {_NEWER_KEY}: 2\n"


@pytest.fixture
def tree() -> Iterator[Tree]:
    with _tree("r") as made:
        yield made


def _give_the_config_a_newer_key(tree: Tree) -> None:
    config = tree.real / ".claude" / "hooks-daemon.yaml"
    config.write_text(config.read_text() + _NEWER_SECTION)


def _cli(tree: Tree, *command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", _CLI_MODULE, "--project-root", str(tree.real), *command],
        cwd=tree.base,
        env=tree.env,
        capture_output=True,
        text=True,
        timeout=Timeout.REQUEST_LONG,
        check=False,
    )


def test_stop_stops_a_daemon_whose_config_holds_a_key_it_does_not_know(tree: Tree) -> None:
    pid = _start_with_init_sh(tree)
    _give_the_config_a_newer_key(tree)

    result = _cli(tree, "stop")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Daemon stopped" in result.stdout
    assert _gone(pid)


def test_status_reports_a_daemon_whose_config_holds_a_key_it_does_not_know(tree: Tree) -> None:
    pid = _start_with_init_sh(tree)
    _give_the_config_a_newer_key(tree)

    result = _cli(tree, "status")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Daemon: RUNNING" in result.stdout
    assert f"PID: {pid}" in result.stdout


def test_stop_and_status_warn_that_the_config_does_not_validate(tree: Tree) -> None:
    _start_with_init_sh(tree)
    _give_the_config_a_newer_key(tree)

    for command in ("status", "stop"):
        result = _cli(tree, command)
        assert "WARNING: Invalid configuration" in result.stderr, command
        assert _NEWER_KEY in result.stderr, command


def test_another_command_still_refuses_the_config(tree: Tree) -> None:
    pid = _start_with_init_sh(tree)
    _give_the_config_a_newer_key(tree)

    result = _cli(tree, "logs")

    assert result.returncode == 1
    assert "Invalid configuration" in result.stderr
    assert _NEWER_KEY in result.stderr
    assert _running_daemon(tree) == pid, "nothing stopped it"
